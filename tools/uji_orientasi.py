"""Pengujian kuantitatif Monitoring Orientasi Siswa (untuk Dokumen C500).

Mengambil N sampel frame dari video uji dengan pipeline yang SAMA seperti aplikasi
(YOLOv8n-pose + ByteTrack + classify + pengecualian guru/poster + voting 7 pengamatan),
lalu menyimpan:
  - hasil_uji_orientasi/sampel_XX_tYY.jpg : frame beranotasi (ID + label) untuk screenshot dokumen
  - hasil_uji_orientasi/uji_orientasi.xlsx : label sistem tiap siswa + kolom AKTUAL untuk diisi manual,
    beserta rumus TP/FP/FN, Precision, Recall, F1, akurasi klasifikasi, dan Counting Accuracy.

Cara pakai (dari folder proyek cctv):
    pip install openpyxl
    python tools/uji_orientasi.py videos/classroom.mp4 --start 1.5 --interval 3 --n 10
"""
import argparse, sys, pathlib
from collections import deque
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import cv2
from backend import config
from backend.cv.orientation import classify, CATS
from backend.cv.pipeline import Pipeline, COLORS

LABEL = {"depan": "Menghadap Depan", "belakang": "Menghadap Belakang", "kanan": "Menghadap Kanan",
         "kiri": "Menghadap Kiri", "menunduk": "Menunduk", "tidak_diketahui": "Tidak Diketahui"}


def jalankan(video, start, interval, n, every):
    from ultralytics import YOLO
    cfg = config.load()
    mp = ROOT / cfg["model_path"]
    model = YOLO(str(mp) if mp.exists() else "yolov8n-pose.pt")
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened(): sys.exit(f"Video tidak dapat dibuka: {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 25
    targets = [round((start + k * interval) * fps) for k in range(n)]
    p = Pipeline()                                   # dipakai untuk _auto_excluded & voting
    out = ROOT / "hasil_uji_orientasi"; out.mkdir(exist_ok=True)
    rows, idx, s = [], -1, 0
    while s < len(targets):
        ok, frame = cap.read(); idx += 1
        if not ok: break
        if idx % every and idx != targets[s]: continue
        r = model.track(frame, persist=True, classes=[0], conf=cfg["person_conf"], verbose=False)[0]
        dets = []
        if r.boxes is not None and r.keypoints is not None and len(r.boxes):
            ids = r.boxes.id.int().cpu().tolist() if r.boxes.id is not None else [None] * len(r.boxes)
            for b, kp, tid in zip(r.boxes.xyxy.cpu().numpy(), r.keypoints.data.cpu().numpy(), ids):
                c = classify(kp, cfg["keypoint_conf"])
                if p._auto_excluded(tid, b, c, frame.shape[1], frame.shape[0], cfg):
                    dets.append((tid, b, None)); continue
                if tid is not None:
                    d = p.votes.setdefault(tid, deque(maxlen=7)); d.append(c); c = max(set(d), key=d.count)
                dets.append((tid, b, c))
        if idx == targets[s]:
            t = idx / fps; img = frame.copy()
            for tid, b, c in dets:
                x1, y1, x2, y2 = map(int, b)
                if c is None:
                    cv2.rectangle(img, (x1, y1), (x2, y2), (150, 150, 150), 1)
                    cv2.putText(img, f"ID {tid} diabaikan", (x1, max(14, y1 - 5)), 0, 0.5, (150, 150, 150), 1); continue
                cv2.rectangle(img, (x1, y1), (x2, y2), COLORS[c], 2)
                cv2.putText(img, f"ID {tid}: {c}", (x1, max(14, y1 - 5)), 0, 0.5, COLORS[c], 2)
                rows.append({"sampel": s + 1, "detik": round(t, 1), "id": tid, "sistem": c})
            cv2.putText(img, f"Sampel {s + 1} | t = {t:.1f} s", (12, 30), 0, 0.8, (255, 255, 255), 3)
            cv2.imwrite(str(out / f"sampel_{s + 1:02d}_t{t:05.1f}.jpg"), img)
            print(f"Sampel {s + 1:2d} (t={t:5.1f} s): {sum(1 for x in rows if x['sampel'] == s + 1)} siswa")
            s += 1
    cap.release()
    if s < n: print(f"Peringatan: video hanya cukup untuk {s} sampel.")
    return rows, [(k + 1, round(targets[k] / fps, 1)) for k in range(s)], out


def tulis_excel(rows, samples, path):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.worksheet.datavalidation import DataValidation
    isi = PatternFill("solid", fgColor="FFF2CC"); bold = Font(bold=True)
    wb = Workbook()
    # --- Lembar 1: deteksi per siswa
    d = wb.active; d.title = "Deteksi"
    d.append(["Sampel", "Detik", "Track ID", "Label sistem", "Label aktual (ISI)", "Klasifikasi benar?"])
    for c in d[1]: c.font = bold
    for i, x in enumerate(rows, start=2):
        d.append([x["sampel"], x["detik"], x["id"], x["sistem"], None, f'=IF(E{i}="","",IF(D{i}=E{i},1,0))'])
        d.cell(i, 5).fill = isi
    last = max(2, len(rows) + 1)
    dv = DataValidation(type="list", formula1='"' + ",".join(CATS) + '"', allow_blank=True)
    d.add_data_validation(dv); dv.add(f"E2:E{last}")
    for col, w in zip("ABCDEF", (8, 8, 10, 18, 20, 18)): d.column_dimensions[col].width = w
    # --- Lembar 2: ringkasan per sampel
    s = wb.create_sheet("Per Sampel")
    head = ["Sampel", "Detik"] + [f"Sistem: {LABEL[k]}" for k in CATS] + ["Total terdeteksi",
            "Aktual menghadap depan (ISI)", "TP", "FP", "FN", "Counting Accuracy (%)"]
    s.append(head)
    for c in s[1]: c.font = bold; c.alignment = Alignment(wrap_text=True, vertical="top")
    R = f"Deteksi!$A$2:$A${last}"; L = f"Deteksi!$D$2:$D${last}"; A = f"Deteksi!$E$2:$E${last}"
    for j, (no, t) in enumerate(samples, start=2):
        row = [no, t] + [f'=COUNTIFS({R},$A{j},{L},"{k}")' for k in CATS]
        row += [f"=SUM(C{j}:H{j})", None,
                f'=COUNTIFS({R},$A{j},{L},"depan",{A},"depan")',
                f'=COUNTIFS({R},$A{j},{L},"depan",{A},"<>depan",{A},"<>")',
                f'=IF(J{j}="","",MAX(0,J{j}-K{j}))',
                f'=IF(J{j}="","",IF(J{j}=0,IF(C{j}=0,100,0),MAX(0,(1-ABS(C{j}-J{j})/J{j})*100)))']
        s.append(row); s.cell(j, 10).fill = isi
    e = len(samples) + 1; t = e + 2
    s.cell(t, 1, "TOTAL").font = bold
    for col in "CDEFGHIJKLM": s[f"{col}{t}"] = f"=SUM({col}2:{col}{e})"
    s[f"N{t}"] = f'=IFERROR(AVERAGE(N2:N{e}),"")'
    # --- Lembar 3: metrik akhir (sama dengan persamaan pada C500)
    m = wb.create_sheet("Metrik")
    P = "'Per Sampel'!"
    metrik = [("Jumlah instans aktual menghadap depan (TP + FN)", f"={P}K{t}+{P}M{t}", ""),
              ("TP", f"={P}K{t}", ""), ("FP", f"={P}L{t}", ""), ("FN", f"={P}M{t}", ""),
              ("Precision (%)", f"=IFERROR(B3/(B3+B4)*100,\"\")", "≥ 80%"),
              ("Recall (%)", f"=IFERROR(B3/(B3+B5)*100,\"\")", "≥ 70%"),
              ("F1-Score (%)", f"=IFERROR(2*B6*B7/(B6+B7),\"\")", "≥ 75%"),
              ("Jumlah deteksi yang dinilai", f"=COUNT(Deteksi!F2:F{last})", ""),
              ("Akurasi klasifikasi orientasi (%)", f"=IFERROR(SUM(Deteksi!F2:F{last})/B9*100,\"\")", "≥ 80%"),
              ("Counting Accuracy rata-rata (%)", f"={P}N{t}", "≥ 80%")]
    m.append(["Parameter", "Hasil", "Target"])
    for c in m[1]: c.font = bold
    for r in metrik: m.append(list(r))
    for row in m.iter_rows(min_row=2, min_col=2, max_col=2):
        for c in row: c.number_format = "0.00"
    m.column_dimensions["A"].width = 48; m.column_dimensions["B"].width = 12
    # --- petunjuk
    h = wb.create_sheet("Petunjuk", 0)
    for line in ["CARA MENGISI (kolom kuning):",
                 "1. Buka gambar sampel_XX di folder hasil_uji_orientasi.",
                 "2. Lembar Deteksi: isi 'Label aktual' tiap Track ID sesuai pengamatan Anda (pilih dari daftar).",
                 "3. Lembar Per Sampel: isi 'Aktual menghadap depan' = jumlah SEMUA siswa yang benar-benar menghadap papan",
                 "   pada gambar, TERMASUK yang tidak terdeteksi sistem (agar FN terhitung benar).",
                 "4. Lembar Metrik terisi otomatis: Precision, Recall, F1, akurasi klasifikasi, Counting Accuracy.",
                 "Rumus: Precision=TP/(TP+FP), Recall=TP/(TP+FN), F1=2PR/(P+R),",
                 "Counting Accuracy=(1-|N_sistem-N_aktual|/N_aktual)x100%, akurasi klasifikasi=benar/jumlah deteksi dinilai."]:
        h.append([line])
    h.column_dimensions["A"].width = 110
    wb.save(path)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("video"); ap.add_argument("--start", type=float, default=1.5)
    ap.add_argument("--interval", type=float, default=3.0); ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--every", type=int, default=1, help="proses tiap frame ke-n (1 = setiap frame)")
    a = ap.parse_args()
    rows, samples, out = jalankan(a.video, a.start, a.interval, a.n, a.every)
    tulis_excel(rows, samples, out / "uji_orientasi.xlsx")
    print(f"Selesai. Gambar & Excel tersimpan di: {out}")
