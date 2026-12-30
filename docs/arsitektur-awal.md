# Dari video Galaxy A14 4G ke model 3D di peramban

## Rekomendasi

Pilih **video untuk kemudahan** dan uji **rangkaian foto untuk detail tertinggi**. Mulai dengan satu benda bertekstur yang diam di atas alas bertanda. Hasil utama berupa **GLB bertekstur** yang bisa diputar, diperbesar, dan diperiksa skalanya. Bagian bawah yang tertutup alas tetap tidak diketahui. Tunda ruangan dan benda bening atau mengilap.

Jetson menyimpan unggahan dan hasil, mengantrekan pekerjaan, serta melayani halaman web. Laptop mengambil satu pekerjaan saat menyala. Jalankan COLMAP untuk posisi kamera dan OpenMVS untuk geometri rapat di CPU. [COLMAP memerlukan CUDA untuk tahap rapat](https://colmap.github.io/faq.html). Uji satu video lokal sebelum membangun server.

```mermaid
flowchart LR
    P[Ponsel] -->|HTTPS unggah dan cek status| J[Jetson 8443]
    J <-->|antrean dan sewa| D[(SQLite)]
    J <-->|video dan hasil| F[(Direktori privat)]
    W[Laptop saat aktif] -->|minta tugas dan unduh sumber| J
    W --> A[FFmpeg untuk video atau JPEG asli]
    A --> C[COLMAP CPU]
    C --> M[OpenMVS CPU]
    M --> B[Blender dan validasi]
    B -->|GLB dan metrik| W
    C -.-> S[Brush opsional]
    S -.->|PLY Gaussian| W
    W -->|unggah hasil| J
    J -->|halaman lokal dan model| P
```

## Batas Galaxy A14 4G dan cara merekam

[Samsung Indonesia](https://www.samsung.com/id/smartphones/galaxy-a/galaxy-a14-black-mist-128gb-sm-a145fzkvxid/) mencantumkan kamera utama 50 MP tanpa OIS dan video maksimal 1920 × 1080 pada 30 fps. [Varian Indonesia](https://news.samsung.com/id/samsung-galaxy-a14-pilihan-pasti-untuk-standar-hape-dua-jutaan) memakai Exynos 850 dengan [Mali-G52 MP1](https://semiconductor.samsung.com/processor/mobile-processor/exynos-850/) dan RAM fisik 4 atau 6 GB. SKU serta RAM unit ini belum dikonfirmasi. [Daftar Google](https://developers.google.com/ar/devices) mencantumkan A14 5G saja untuk keluarga A14. Jangan bergantung pada ARCore di A14 4G.

**Sampel terukur dari catatan pemilik.** H.264, 1920 × 1080, yuv420p, sekitar 30 fps, 11,2 detik, 337 bingkai, 17,2 Mbit/detik, rotasi −90°. Gelas plastik tembus cahaya dan sedotan di atas kain bermotif kuat hanya terlihat dari sebagian busur. Beberapa bingkai kabur. Gunakan untuk menguji orientasi dan diagnosis kegagalan. Posisi kamera bisa diperkirakan dengan baik dari pola kain sementara gelas hilang karena pantulan dan pembiasan berubah menurut sudut. Uji penerimaan perlu benda tidak tembus cahaya dengan lintasan lengkap.

1. Pilih benda kaku berukuran sekitar 10–25 cm, misalnya patung tanah liat bercorak. Gunakan cahaya lembut tetap. Hindari bayangan tangan, orang bergerak, pantulan dan pola berulang.
2. Letakkan di tengah alas datar. Cetak empat penanda ArUco bernomor 0 sampai 3 di sekelilingnya dengan ruang putih. Ukur jarak pusat 0–1 untuk skala dan 2–3 untuk pemeriksaan, masing-masing sekitar 200 mm atau lebih. Catat hasil ukur sebenarnya. Tandai juga satu dimensi benda untuk uji awal.
3. Pakai kamera utama 1×, 1080p 30 fps SDR, pegang dengan dua tangan. Kunci fokus, eksposur dan keseimbangan putih jika tersedia. Usahakan rana 1/250 detik atau lebih cepat dalam cahaya cukup. Matikan HDR, zoom digital, pergantian lensa, mode potret dan stabilisasi digital bila bisa.
4. Berjalan mengelilingi benda selama 60–90 detik. Ambil dua putaran penuh dari elevasi sekitar 15° dan 45°, lalu satu busur tinggi untuk bagian atas. Geser posisi kamera, jaga orientasi layar, usahakan benda mengisi sekitar 60% tinggi bingkai. Sisakan pandangan cukup lebar agar setiap penanda terlihat tajam dari beberapa sudut. Jangan putar bendanya.
5. Pilih berkas kamera asli dari penyimpanan. Aplikasi pesan dan sebagian pemilih galeri bisa mengodekan ulang video. Kompresi tambahan menghapus detail kecil, menambah artefak pada tepi dan dapat mengubah warna atau waktu bingkai. Bandingkan ukuran dan hash dengan salinan asli pada uji pertama.

**Alternatif foto.** Berhenti setiap 8–10° untuk dua putaran dan tambah 12 foto dari atas, total 84–102 JPEG asli 4:3. Jaga lensa dan mode tetap sama. Bandingkan mode standar dengan 50 MP bila tersedia pada 10 posisi terang sebelum memilih satu mode. Satu bingkai FHD hanya 2,07 MP. Rasio nominal hingga 24 kali jumlah piksel tidak menjamin detail optik setara. Foto berpeluang menang karena kamera berhenti dan sumber lebih besar.

Bandingkan foto dan video pada benda, pencahayaan, sudut, batas segitiga dan atlas yang sama. Sisihkan enam foto acuan tajam di luar kedua set. Pilih foto untuk detail bila huruf atau pola kecil lebih terbaca pada sedikitnya empat dari enam perbandingan buta dan kriteria bentuk tetap lulus. Jika seri, pertahankan video.

## Arti hasil yang baik

Semua angka penerimaan berikut **target awal**, belum hasil pengukuran. Nilai preset detail pada video yang sama. Simpan pembilang, penyebut, resolusi dan alasan gagal bersama hasil.

| Pemeriksaan | Target dan cara mengukur |
|---|---|
| Kamera | Satu rekonstruksi berhasil menentukan pose ≥90% bingkai terpilih, tanpa celah azimut >20° pada masing-masing dua putaran. Rata-rata galat reproyeksi ≤1 piksel pada gambar masukan COLMAP. |
| Bentuk | Bandingkan siluet render dan garis luar yang dijiplak manual pada 6 pandangan tersebar. Irisan dibagi gabungan area ≥0,95 rata-rata. Tak ada sisi utama hilang, permukaan ganda atau alas menempel. |
| Skala | Setelah kalibrasi 0–1, galat absolut relatif jarak 2–3 ≤2%. Periksa juga dimensi benda pada GLB terhadap penggaris, target ≤3%. Pengukuran kedua ini menangkap kesalahan ekspor. |
| Tekstur | Periksa 8 arah pada ukuran layar dan perbesaran 2×. Tidak ada bidang kosong, huruf ganda atau sambungan mencolok pada permukaan yang terekam. |
| Ponsel | GLB ≤10 MiB. Dari sentuhan hingga dapat diputar ≤8 detik dengan cache kosong pada laju efektif ≥30 Mbit/detik. Median ≥24 fps selama orbit 20 detik, tanpa tab dimuat ulang. Catat tipe ponsel dan peramban. |
| Splat opsional | Rata-rata PSNR ≥25 dB dan SSIM ≥0,85 pada 10% pandangan tersisih. Uji juga batas waktu dan fps yang sama. |

Pemeriksaan visual, siluet dan penggaris dilakukan saat validasi preset. Status `ready` berarti paket lolos pemeriksaan otomatis dan bisa dibuka. Tampilkan pemeriksaan manual yang belum dilakukan sebagai “belum diuji”.

## Alur kerja laptop

Gunakan versi acuan di bawah untuk percobaan yang bisa diulang. Catat versi aktual, konfigurasi build, hash input, waktu, memori puncak, ukuran berkas dan parameter setiap tahap. Menurut pemeriksaan lokal, pycolmap 4.2.1 dapat dipasang pada Python 3.10 CPU. Pisahkan Blender sebagai proses tersendiri. Versi lokal FFmpeg dan Blender belum dipastikan. Angka konfigurasi merupakan titik awal.

| Parameter | Pratinjau | Detail |
|---|---:|---:|
| Bingkai sasaran, sisi panjang maksimum | 60 × 1280 px | 160 × 1920 px atau 84–102 foto × 2400 px |
| Fitur SIFT per gambar, rentang pencocokan | 4096, 8 | 8192, 12 |
| Sisi panjang peta kedalaman, kamera tetangga, dukungan fusi | 960 px, 4, 2 | 1920 px, 6, 3 |
| Target segitiga, satu atlas JPEG, kualitas | 35.000, 1024², 82 | 100.000, 2048², 90 |
| Batas paket GLB | 4 MiB | 10 MiB |

### 1. Periksa video dan pilih gambar

- **FFprobe dan FFmpeg 7.1.6** menerima MP4/MOV H.264 atau HEVC SDR. Baca `-show_streams -show_format`, matriks rotasi, transfer warna, dimensi dan durasi. Batasi 2 GiB, 120 detik, 1920 × 1080 termasuk potret, 3.600 bingkai terdekode. Hentikan bila batas nyata terlampaui, waktu mundur atau video rusak.
- Dekode hanya aliran video utama. Biarkan `-autorotate` bekerja sekali, gunakan `-fps_mode passthrough`. Untuk laju variabel, gunakan waktu presentasi setiap gambar dari `-show_frames` pada aliran yang sama, cocokkan urutan dengan jumlah hasil dekode. Tolak perubahan orientasi atau dimensi. Untuk PQ, HLG, Dolby Vision atau warna meragukan, minta rekam SDR agar tekstur tidak pudar. Jangan menebak konversi HDR.
- **OpenCV 4.12.0** menilai gambar kecil selebar maksimal 640 px, sekitar 6 kandidat per detik berdasarkan waktu. Bagi durasi menjadi sebanyak sasaran bingkai. Pilih varians Laplacian tertinggi di tengah tiap interval. Lewati kandidat di bawah 40% median ketajaman klip atau perpindahan median fitur terlacak <1,5% lebar sejak pilihan terakhir. Cari pengganti dari interval yang sama.
- Jaga kesinambungan dengan melacak sudut antargambar. Bila <50% dari sedikitnya 50 sudut bertahan, sisipkan kandidat antara keduanya. Batasi tambahan 20%. Bila <80% sasaran tercapai atau putaran terputus, minta gerak lebih pelan. Pada putaran kedua simpan pilihan sebagai PNG berurutan dengan indeks nol di depan dan tabel waktu. Jangan memperbesar sumber.
- **Jalur foto** melewati FFmpeg. Baca JPEG satu per satu dengan OpenCV, terapkan orientasi EXIF sekali, periksa ukuran konsisten dan urutan waktu, lalu ekspor PNG tanpa metadata lokasi. Batasi 52 MP per foto. Periksa ketajaman dan tumpang tindih seperti di atas tanpa membagi interval waktu. Minta ganti sudut yang kabur.

### 2. Pulihkan kamera dan skala

- **pycolmap 4.2.1** memakai PNG. Jalankan `extract_features` dengan `camera_mode=CameraMode.SINGLE`, `reader_options.camera_model='SIMPLE_RADIAL'` dan `extraction_options.sift.max_num_features` sesuai preset. Jalankan `match_sequential` dengan rentang tetangga sesuai tabel. Gunakan `device=Device.cpu` untuk kedua tahap dan anggarkan 6 utas. Lanjutkan `incremental_mapping` untuk pose dan titik jarang.
- Pilih rekonstruksi terbesar dari keluaran sparse. Baca `num_reg_images()`, `compute_mean_reprojection_error()` dan sebaran pusat kamera. Hitung azimut terhadap pusat alas setelah penanda ditemukan. Target pratinjau ≥80% dan ≤1,5 px, detail mengikuti tabel penerimaan. Jika gagal, coba sekali `match_exhaustive` di CPU lalu petakan ulang. Jika tetap terpecah, minta rekam ulang. Jangan gabungkan fragmen secara paksa.
- Gunakan latar diam untuk membantu penentuan pose. Bila gerak latar mengganggu, coba `reader_options.mask_path` dengan hitam pada area bergerak dan putih pada benda serta penanda. Masker ini hanya menyaring fitur. Pemotongan geometri tetap diperlukan.
- Jalankan `undistort_images` dengan `output_type="COLMAP"` pada gambar yang sudah dibatasi ukurannya. Hasilnya `dense/images/` dan `dense/sparse/`. Deteksi sudut ArUco kamus `DICT_6X6_250` pada gambar terkoreksi. Triangulasikan tiap sudut dari ≥3 kamera berbeda, rata-ratakan empat sudut untuk pusat. Tolak bila reproyeksi penanda >2 px.
- Skala meter per unit = panjang 0–1 dalam meter dibagi jarak 3D 0–1. Bentuk bidang alas dari penanda kalibrasi 0 dan 1, arah atas menuju kamera. Sisihkan 2 dan 3 dari penentuan skala. Jika acuan hilang atau validasi meleset, hentikan dengan petunjuk memperlihatkan alas. Simpan transformasi untuk ekspor, pertahankan koordinat kamera asli saat membuat tekstur.

### 3. Bangun permukaan dan paket ponsel

- Pilih arsip resmi **OpenMVS 2.4.0 Ubuntu x64** dan periksa SHA-256 terbitan. Pilihan ini menghindari citra COLMAP CUDA 3,4 GB menurut pemeriksaan lokal. Uji kompatibilitas pustaka Linux sebelum pemakaian. Gunakan `--max-threads 4` dan, hanya bila opsi tersedia, `--cuda-device -2` pada densifikasi, mesh serta tekstur. `InterfaceCOLMAP -i dense/ --image-folder dense/images/ -o scene.mvs` mengimpor kamera dan gambar. Pastikan jumlah kamera sama dan semua gambar terbaca. Jika gagal, periksa struktur folder dan versi sebelum melanjutkan.
- `DensifyPointCloud -i scene.mvs -o dense.mvs --resolution-level 0` memakai `--max-resolution`, `--number-views` dan `--number-views-fuse` sesuai preset. Periksa awan titik PLY di atas alas pada delapan sektor mengelilingi objek. Sektor kosong memerlukan inspeksi gambar terkait. Jika kehabisan memori, turunkan resolusi satu tingkat dan laporkan perubahan, jangan diam-diam menyatakan detail lulus.
- `ReconstructMesh -i dense.mvs -o mesh.mvs --close-holes 0` menghasilkan `mesh.ply`. **Blender 4.5.3** memotong bidang meja dan luar area tengah yang dibatasi penanda, membuang segitiga degenerat dan komponen lepas kecil. Pertahankan bagian tipis. Bila potongan menyentuh objek, koreksi batas dan ulangi dari PLY.
- Gunakan Decimate mode Collapse hingga target segitiga bila perlu. Pertahankan koordinat dan sumbu asal saat menulis `clean.ply`. Bandingkan proyeksi sebelum dan sesudah pada 6 kamera, target perubahan luas siluet <1%. Jika gagal, kurangi penyederhanaan. Hindari menambal lubang besar yang tidak teramati.
- `TextureMesh -i dense.mvs -m clean.ply --close-holes 0 --resolution-level 0 --export-type obj -o textured.mvs` menghasilkan OBJ, MTL dan tekstur. Periksa UV dan cakupan. Jika atlas terlalu besar, coba level 1. Bila banyak atlas, kemas ulang UV dan panggang warna dasar tanpa pencahayaan ke satu atlas di Blender.
- Di Blender terapkan transformasi ke meter, pusatkan di alas dan periksa orientasi. Gunakan warna dasar sRGB tanpa tambahan bayangan. Turunkan atlas ke batas preset, gunakan JPEG tanpa alfa. Ekspor `bpy.ops.export_scene.gltf` dengan `export_format='GLB'`, `export_image_format='JPEG'` dan `export_jpeg_quality` sesuai tabel. Verifikasi ukuran dan dimensi tekstur tertanam.
- Buka ulang GLB, cek indeks, koordinat tanpa NaN atau nilai tak terhingga, batas ukuran, skala, sumbu atas dan ketiadaan URI eksternal. Bila terlalu besar, coba atlas 1024² lalu kurangi segitiga dan ulangi uji siluet. Bila masih gagal, kembalikan kode penyebab. Hasil yang dikirim hanya `model.glb` dan `metrics.json`.

### 4. Percobaan terpisah untuk tampilan fotorealistis

**Brush 0.3.0** boleh memakai gambar terkoreksi dan pose yang sama setelah GLB berhasil. Dukungan Intel merupakan klaim pengembang. Belum ada pengukuran untuk GPU terintegrasi laptop ini. Coba sisi panjang 960 px, 1.000 langkah dan 50.000 Gaussian dahulu. Jika stabil, uji 7.000 langkah dengan batas 100.000 Gaussian.

Sisihkan setiap gambar ke-10 sebelum pelatihan. Pose boleh berasal dari semua gambar, tetapi hitung ulang warna titik awal dari gambar latih saja. Bandingkan render dengan gambar uji pada resolusi, ruang warna sRGB, potongan objek dan latar yang sama. Laporkan PSNR RGB serta SSIM luminans per gambar dan rata-ratanya. Jangan menilai dari pandangan latih.

Ekspor PLY Gaussian, potong latar memakai batas alas dan uji lagi setelah konversi ke KSPLAT. Apabila driver gagal, hasil berkedip atau ponsel lambat, pertahankan GLB. Cabang ini masih eksperimen lokal di luar kontrak server pertama.

**Depth Anything 3 Small** belum dijadikan pemulihan otomatis. Kedalaman prediksi bisa tampak meyakinkan pada sisi yang kurang teramati. Uji terpisah hanya jika merekam ulang sulit, bandingkan terhadap panjang kontrol dan siluet yang sama. Jangan campur geometri dugaan dengan hasil terukur.

## Server dan siklus pekerjaan

Jalankan satu kontainer ARM64 khusus pada **HTTPS 8443 di LAN**. Pertahankan layanan deteksi HTTP 8080 tanpa perubahan. Isolasi ini memisahkan izin, berkas dan siklus pembaruan. Python sistem 3.6.9 telah berakhir dukungannya. Pilih `python:3.12.16-slim-bookworm` dan Tornado 6.6.2 untuk HTTPS serta aliran berkas. Gunakan pustaka standar untuk SQLite bawaan, hash, token dan pengelolaan berkas. Kunci digest citra dan catat versi SQLite saat uji ARM64.

Satu proses, satu penulis SQLite dan antrean FIFO cukup. Jalankan I/O disk serta hash di utas terpisah agar detak sewa tetap dilayani. Batasi dua transfer serentak, satu unggahan aktif, satu pekerjaan komputasi dan memori kontainer 384 MiB sebagai batas uji. Tidak perlu broker, basis data jaringan atau GPU di server.

```mermaid
stateDiagram-v2
    [*] --> uploading
    uploading --> queued: sumber lengkap dan sah
    uploading --> failed: hash salah atau kedaluwarsa
    queued --> running: laptop mengambil sewa
    running --> queued: kendala sementara atau sewa habis dan masih ada jatah
    running --> failed: galat tetap atau jatah habis
    running --> ready: paket sah dan tercatat
    failed --> [*]: retensi berakhir
    ready --> [*]: retensi berakhir
```

### Kontrak HTTP versi 1

Semua rute di bawah berawalan `/v1`. Gunakan JSON kecuali transfer biner. `J` berarti `/jobs/{id}`. ID acak dibuat server. Gunakan `401/403` untuk masalah identitas atau hak, `409` untuk konflik, `413` untuk batas ukuran, `422` untuk data salah dan `507` untuk kuota.

| Pemanggil dan metode | Perilaku |
|---|---|
| Ponsel · `POST /session` | Tukar kode pemasangan sekali pakai dengan cookie sesi dan token CSRF. |
| Ponsel · `POST /jobs` | Kirim `type, bytes, sizes, preset, mm01, mm23` dan `Idempotency-Key`. Validasi rentang, pesan ruang dan balas 201 dengan `id, offset, chunkBytes`. Kunci sama dan isi sama mengembalikan ID awal. Isi berbeda mendapat 409. |
| Ponsel · `GET /jobs`, `GET J` | Daftar milik sesi pemilik dan rincian `state, offset, stage, attempts, error, artifacts`. Tampilkan “menunggu laptop” saat antre. |
| Ponsel · `PUT J/source` | Kirim berurutan potongan 4 MiB kecuali bagian akhir, `Content-Range` dan `X-Chunk-SHA256`. Balas 200 dengan offset berikutnya. Jika berbeda balas 409 dengan offset sah. |
| Ponsel · `POST J/complete` | Kirim daftar berurutan SHA-256 potongan. Server memeriksa ukuran dan seluruh potongan sambil menghitung SHA-256 berkas utuh, lalu mengantrekan sekali. Ulangan identik mengembalikan status sekarang. |
| Laptop · `POST /claim` | Ambil tugas tertua yang waktunya tiba. Balas 204 bila kosong, atau 200 dengan ID, parameter, hash sumber, nomor percobaan, token sewa dan batas waktunya. |
| Laptop · `GET J/source`, `POST J/heartbeat` | Unduh asli dan periksa hash. Kirim nama tahap setiap 60 detik, terima batas waktu sewa baru. |
| Laptop · `PUT J/results/{kind}` | `kind` hanya `glb` atau `metrics`. Kirim panjang dan SHA-256. Batasi sesuai preset dan 64 KiB untuk JSON. Pengiriman ulang isi sama aman. |
| Laptop · `POST J/finish`, `POST J/fail` | Cocokkan daftar hash dua hasil dan terbitkan bersama, atau laporkan kode galat yang dipetakan server ke sementara atau tetap. Ulangan penyelesaian identik mendapat respons awal. |
| Ponsel · `GET J/results/{kind}` | Hanya hasil `ready` milik pemilik. Kirim panjang, ETag hash dan tipe `model/gltf-binary` atau `application/json`. |

Untuk `type=video`, unggah satu berkas. Untuk `type=photos`, kirim byte JPEG berurutan sebagai satu aliran, tanpa ZIP. `sizes` mencantumkan panjang setiap berkas sesuai urutan, jumlahnya harus sama dengan `bytes` dan maksimum total 2 GiB. Batasi 120 foto, masing-masing ≤32 MiB. Laptop memisahkan kembali berdasarkan panjang. Bentuk potongan di ponsel tanpa menggabungkan semua isi ke RAM.

Gunakan Web Crypto untuk setiap potongan. Simpan ID dan kunci permintaan di ponsel. Setelah koneksi putus, baca offset lewat `GET J`, pilih ulang berkas bila perlu, lalu lanjutkan dari offset itu. Hitung daftar hash dari satu berkas yang sama termasuk bagian awal. Dengan begitu server mendeteksi jika dua sumber tercampur. Bila respons hilang, baca ulang offset sebelum mengirim ulang. Potongan salah ditolak tanpa memajukan offset. Ketidakcocokan akhir membuat tugas gagal.

Laptop memeriksa antrean setiap 30 detik saat aktif. Klaim dalam transaksi `BEGIN IMMEDIATE` menaikkan `attempts` dan menetapkan sewa 5 menit. Setiap operasi laptop sesudah klaim memerlukan `X-Lease` yang cocok dengan percobaan aktif. Gunakan jam server. Setelah tidur, hentikan proses lama bila sewa tidak sah.

Periksa masa sewa saat mulai dan sebelum komit. Kembalikan pekerjaan yang terputus ke antrean setelah 1 lalu 5 menit, maksimum 3 klaim. Tolak hasil basi dengan 409. Simpan tanda terima akhir per percobaan agar permintaan identik yang kehilangan respons bisa dikenali tanpa mengaktifkan lagi sewanya. Galat kualitas atau format langsung `failed`. Rekaman baru memperoleh ID baru.

### Penyimpanan dan pemulihan

- `state.sqlite` memuat `jobs(id, owner, key, request_hash, type, sizes, preset, mm01, mm23, bytes, offset, sha256, manifest_hash, state, stage, attempts, next_at, error, created, updated, finished)`. Unik pada `(owner,key)`. Indeks antrean pada `(state,next_at,created)`.
- `attempts(job_id, n, lease_hash, expires, receipt)`, `results(job_id, n, kind, bytes, sha256)` dan `sessions(token_hash, owner, expires)` memakai kunci sesuai identitas masing-masing. Rujuk hasil hanya dari percobaan yang selesai sah.
- Satu volume privat baru berisi basis data dan `jobs/{id}/source.part` yang menjadi `source.bin`. Simpan hash daftar potongan pada `manifest_hash`. Hasil berada di `jobs/{id}/attempts/{n}/model.glb` dan `metrics.json`. Semua nama ditentukan server. Direktori sementara laptop per percobaan menampung video atau foto, PNG, basis data COLMAP, sparse, dense, mesh dan paket.
- Setiap potongan dikunci per pekerjaan, diverifikasi, ditulis berurutan dan disinkronkan sebelum offset dikomit. Gunakan jurnal SQLite standar dengan `synchronous=FULL`. Setelah listrik putus, pangkas ekor unggahan yang melampaui offset tercatat. Jika berkas lebih pendek, tandai gagal karena rusak.
- Tulis hasil ke `.part`, sinkronkan, ganti nama pada sistem berkas yang sama, lalu sinkronkan direktori sebelum transaksi metadata. Terapkan urutan yang sama saat meresmikan sumber. Saat mulai, cocokkan berkas dan status. Bila sumber sudah berganti nama sementara status masih `uploading`, verifikasi ulang saat `complete` diulang. Bersihkan hasil yatim setelah sewa berakhir.
- Kuota aplikasi 12 GiB termasuk berkas parsial, reservasi, hasil dan log. Jaga ruang bebas sistem ≥10 GiB. Tolak pekerjaan baru bila proyeksi melewati salah satu batas. Batasi log berputar 20 MiB. Selama komputasi, catat hanya perubahan tahap dan perpanjangan sewa, tanpa menulis setiap permintaan baca.
- Buang unggahan diam setelah 24 jam dan berkas percobaan gagal setelah sewa berakhir. Simpan sumber hingga 48 jam setelah status akhir, hasil dan catatan 30 hari. Jangan hapus sumber saat masih antre atau berjalan. Bersihkan ruang kerja laptop setelah tanda terima atau sewa batal. Simpan sumber asli di ponsel sampai hasil diperiksa.

## Penampil dan keamanan

- Sajikan HTML, modul JavaScript, CSS dan semua dependensi langsung dari Jetson agar tetap berfungsi ketika internet mati. Gunakan **Three.js r180**, GLTFLoader dan OrbitControls untuk sentuh, cubit dan atur ulang kamera. Muat satu GLB saja. Render saat kamera berubah, mulai dengan rasio piksel 1 dan sisi panjang kanvas maksimal 1280 px. Tampilkan pesan kompatibilitas jika WebGL 2 tidak tersedia.
- Periksa batas tekstur perangkat. Anggarkan untuk varian 4 GB. Atlas 2048² RGBA8 memerlukan sekitar 21 MiB dengan mipmap, hasil hitung 2048² × 4 × 4/3, sebelum salinan CPU dan geometri. Jika memori sempit atau konteks hilang, tawarkan pekerjaan pratinjau dari sumber asli. Jangan menjanjikan batas RAM ponsel universal.
- Uji opsional **GaussianSplats3D 0.4.7** dengan PLY berisi parameter Gaussian, berbeda dari PLY titik OpenMVS. Gunakan KSPLAT ≤10 MiB untuk pengiriman percobaan. Matikan `sharedMemoryForWorkers` dan `gpuAcceleratedSort` dahulu. Ukur biaya pengurutan saat kamera bergerak. Bila gagal, buka GLB.
- Gunakan nama DNS lokal khusus dan sertifikat TLS tepercaya di ponsel dan laptop. Simpan kunci CA di luar server. Batasi antarmuka dan firewall ke jaringan rumah. Uji aturan port Docker dari jaringan lain. Jangan gunakan lagi nama host layanan 8080 untuk cookie aplikasi.
- Kode pemasangan acak dari konsol admin berlaku 5 menit, batasi percobaan. Sesi pemilik 30 hari memakai cookie `Secure`, `HttpOnly`, `SameSite=Strict`. Periksa Host, Origin dan token CSRF pada perubahan lewat peramban. Worker memakai token Bearer acak terpisah dengan hak klaim dan tugas yang disewa saja. Rotasi dan cabut secara lokal.
- Simpan hash token di server, rahasia worker di berkas berizin 0600 dan kunci TLS sebagai berkas baca-saja. Hindari rahasia dalam URL, citra, log dan repositori. Batasi asal skrip dan koneksi ke aplikasi sendiri. Jangan layani direktori unggahan sebagai aset statis.
- Jalankan kontainer tanpa root, tanpa hak istimewa tambahan, sistem berkas dasar baca-saja. Pasang hanya volume baru dan rahasia khusus. Tidak ada soket Docker, direktori induk, berkas, kredensial atau volume proyek lama. Tolak symlink, nama dari klien dan jenis hasil di luar daftar izin.
- Perlakukan video dan foto sebagai masukan berbahaya. Jetson hanya memeriksa ukuran, tanda format dan hash. Laptop memisahkan pengatur transfer berizin jaringan dari kontainer pemroses tanpa jaringan atau token. Batasi direktori masukan baca-saja dan ruang kerja per tugas, pakai seccomp, batas proses, RAM, disk dan waktu. Jalankan FFprobe juga di sana, dengan argumen tetap tanpa shell dan `-protocol_whitelist file`. Tolak playlist serta referensi eksternal. Periksa pembaruan keamanan sebelum mengunci ulang versi.
- Akses jarak jauh memerlukan persetujuan tersendiri. Utamakan VPN privat. Bila memilih Cloudflare, verifikasi kepemilikan dan izin penggunaan ulang, atur rute baru serta Access di dasbor tunnel berbasis token, uji autentikasi dan batas unggahan. SSH yang berfungsi tidak membuktikan adanya rute web. Jangan publikasikan 8080.

## Anggaran sumber daya

**Terukur dari catatan 30 Desember 2026.** Jetson Nano 4 GB, empat inti, JetPack 4.6.1, Ubuntu 18.04. Saat layanan deteksi berjalan tersisa sekitar 1,7 GB RAM, swap 2 GB dan ruang 35 GB dari microSD 58 GB. Laptop i5-13420H memiliki 12 utas, RAM 23 GB dengan sekitar 14 GB tersedia, disk kosong 55 GB, grafis Intel terintegrasi tanpa CUDA. Laptop kadang mati. Ponsel Galaxy A14 4G.

**Semua angka tabel berikut perkiraan perencanaan**, untuk satu klip 90 detik preset detail. RAM adalah puncak tahap, disk adalah tambahan ruang kerja, waktu tidak mencakup antrean. Rentang waktu adalah hipotesis untuk menentukan kapan memeriksa kemajuan, belum ada tolok ukur perangkat.

| Tahap laptop | RAM GiB | Disk GiB | Waktu perkiraan | Dasar perkiraan |
|---|---:|---:|---:|---|
| Unduh dan verifikasi | 0,1–0,3 | 0,18–2 | 0,5–10 menit | 90 detik pada laju sampel ≈194 MB hingga batas unggah, Wi-Fi 30–60 Mbit/detik efektif |
| Dekode dan seleksi | 0,5–2 | 0,5–2 | 2–15 menit | Beberapa lintasan dekode, 160 RGB 1920 × 1080 mentah sekitar 0,93 GiB |
| Fitur, pencocokan dan pose | 2–8 | 0,5–3 | 10–90 menit | Sekitar 1,3 juta deskriptor dan ribuan pasangan lokal, optimasi berulang |
| Koreksi gambar dan penanda | 1–3 | 0,5–2 | 1–10 menit | Satu salinan gambar serta triangulasi sudut |
| Kedalaman dan fusi | 5–11 | 3–12 | 45–360 menit | 160 × 1920 × 1080 piksel, beberapa peta per gambar dan enam tetangga |
| Permukaan dan pemotongan | 3–10 | 1–4 | 5–60 menit | Triangulasi, indeks ruang dan salinan mesh sambil menyederhanakan |
| Tekstur, GLB dan uji | 2–8 | 0,5–4 | 5–45 menit | Pemilihan tampilan, atlas perantara dan kemungkinan pemanggangan ulang |
| Brush terpisah | 3–10 | 0,2–2 | Batasi uji 15 menit | Memori grafis berbagi RAM. Waktu konvergensi belum dapat diperkirakan. |

Untuk foto, perkirakan tambahan RAM dekode 0,15–0,6 GiB untuk satu gambar 50 MP RGB beserta salinannya. Sekitar 100 foto 2400 × 1800 menghasilkan 1,21 GiB RGB. Ukur ulang waktu pada sampel 10 foto sebelum memperkirakan satu set penuh.

Mulai dengan batas proses gabungan 11 GiB dan ruang kerja 32 GiB. Sisakan 10 GiB disk di luar ruang kerja setelah citra tersedia. Jalankan tahap bergantian. Batasi satu percobaan dasar 12 jam. Hentikan sebelum swap berat dan coba pratinjau jika perlu. Catat puncak memori kontainer, penggunaan direktori dan durasi tiap tahap untuk mengganti perkiraan. Uji pratinjau lebih dulu karena jumlah piksel kedalamannya sekitar sepersepuluh preset detail.

## Risiko dan percobaan termurah

| Risiko | Uji dan tindakan |
|---|---|
| Video berubah saat dipilih, HDR atau rotasi keliru | Bandingkan hash dan lima gambar dari klip potret pendek dengan aslinya. Bila berubah, gunakan pemilih berkas asli dan SDR. |
| Pose mengikuti latar atau alas keliru | Tinjau lintasan, proyeksi empat penanda dan siluet pada pratinjau. Ulangi dengan cahaya merata dan alas lebih lebar. |
| Detail melebihi RAM atau durasi yang disukai | Ukur 30 gambar berurutan di resolusi detail sebelum satu putaran penuh. Kurangi tetangga atau resolusi bila menyentuh batas. |
| Citra ARM64 tidak cocok dengan kernel lama atau mengganggu deteksi | Uji layanan kosong dan satu transfer sambil memeriksa respons 8080 serta RAM. Bila gagal, hentikan kontainer baru dan kaji kompatibilitas tanpa melemahkan isolasi. |
| Wi-Fi putus, laptop tidur atau media penyimpanan penuh | Putuskan unggahan, ulangi permintaan terakhir, simulasikan sewa basi dan kuota kecil. Harus hanya ada satu hasil sah dan sumber yang identik. |
| Peramban kehabisan memori atau Intel tidak cocok dengan Brush | Coba atlas 1K lalu 2K pada ponsel, ukur orbit. Uji Brush terbatas secara terpisah. Pertahankan preset yang lolos. |

## Tahap pembangunan dan syarat selesai

0. **Satu video nyata di laptop tanpa server.** Uji gelas untuk diagnosis, lalu gunakan benda tidak tembus cahaya di alas bertanda untuk penerimaan. Dari video asli hingga GLB yang dibuka ulang di Blender, jalankan pratinjau kemudian detail. Catat biaya, galat skala, pose, siluet dan tekstur. Lanjut bila detail memenuhi sasaran geometri dan visual dalam batas sumber daya.
1. **Penampil LAN.** Sajikan satu GLB contoh melalui HTTPS dengan autentikasi. Matikan internet, periksa muat dan fps di ponsel. Pastikan permintaan tanpa sesi ditolak dan layanan lama tetap berjalan.
2. **Unggahan dan antrean.** Uji video dahulu. Tambahkan pilihan foto jika uji banding lokal berhasil. Uji berkas yang terputus di tengah, mulai ulang server dan selesaikan tanpa mengunggah ulang bagian sah. Hash cocok, tugas tetap antre selama laptop mati, kuota bekerja.
3. **Alur lengkap.** Ambil pekerjaan otomatis, simulasikan laptop tidur melewati sewa, tolak hasil usang dan buka satu hasil sah di ponsel. Uji kedaluwarsa berkas serta kegagalan input rusak.
4. **Opsional.** Pertahankan splat hanya bila pandangan uji dan ponsel lulus serta tampilan memberi manfaat nyata dibanding GLB. Pertimbangkan ruangan setelah beberapa objek berhasil konsisten.

## Keputusan pemilik

1. **Keluaran utama** — pilih GLB dengan skala teruji. Tunda splat.
2. **Cara rekam** — mulai dengan video SDR dan alas empat penanda. Pilih foto untuk detail bila menang uji banding.
3. **Kecepatan** — mulai dari pratinjau, pilih detail ketika laptop bisa dibiarkan menyala.
4. **Penyimpanan** — gunakan kuota 12 GiB, sumber 48 jam setelah selesai dan hasil 30 hari.
5. **Akses** — batasi ke LAN dengan HTTPS. Biarkan tunnel lama terpisah.

## Sumber teknis dan lisensi

Versi di bawah adalah acuan desain. Periksa ulang opsi pada biner yang benar-benar dipakai dan lisensi dependensi sebelum membagikan paket.

- [FFmpeg 7.1.6](https://ffmpeg.org/download.html), [opsi FFmpeg](https://ffmpeg.org/ffmpeg.html), [FFprobe](https://ffmpeg.org/ffprobe.html) dan [pembatasan protokol](https://ffmpeg.org/ffmpeg-protocols.html). [LGPL 2.1+ atau GPL menurut build](https://ffmpeg.org/legal.html).
- [OpenCV Python headless 4.12.0.88](https://pypi.org/project/opencv-python-headless/4.12.0.88/) memakai OpenCV Apache 2.0, skrip kemasan MIT. [Deteksi ArUco](https://docs.opencv.org/4.x/d5/dae/tutorial_aruco_detection.html).
- [pycolmap 4.2.1](https://pypi.org/project/pycolmap/4.2.1/) dan [lisensi BSD 3-Clause](https://github.com/colmap/colmap/blob/4.2.1/COPYING.txt). API versi ini untuk [ekstraksi](https://github.com/colmap/colmap/blob/4.2.1/src/pycolmap/pipeline/extract_features.cc), [pencocokan](https://github.com/colmap/colmap/blob/4.2.1/src/pycolmap/pipeline/match_features.cc), [pemetaan](https://github.com/colmap/colmap/blob/4.2.1/src/pycolmap/pipeline/sfm.cc) dan [koreksi gambar](https://github.com/colmap/colmap/blob/4.2.1/src/pycolmap/pipeline/images.cc).
- [OpenMVS 2.4.0 dan checksum](https://github.com/cdcseacave/openMVS/releases/expanded_assets/v2.4.0), [AGPL v3](https://github.com/cdcseacave/openMVS/blob/v2.4.0/LICENSE). Opsi [impor](https://github.com/cdcseacave/openMVS/blob/v2.4.0/apps/InterfaceCOLMAP/InterfaceCOLMAP.cpp), [kedalaman](https://github.com/cdcseacave/openMVS/blob/v2.4.0/apps/DensifyPointCloud/DensifyPointCloud.cpp), [mesh](https://github.com/cdcseacave/openMVS/blob/v2.4.0/apps/ReconstructMesh/ReconstructMesh.cpp) dan [tekstur](https://github.com/cdcseacave/openMVS/blob/v2.4.0/apps/TextureMesh/TextureMesh.cpp).
- [Blender 4.5.3 melalui bpy, GPL 3.0](https://pypi.org/project/bpy/4.5.3/), [opsi ekspor glTF](https://github.com/blender/blender/blob/v4.5.3/scripts/addons_core/io_scene_gltf2/__init__.py) dan [spesifikasi glTF 2.0](https://github.com/KhronosGroup/glTF/blob/main/specification/2.0/Specification.adoc).
- [Three.js r180, MIT](https://github.com/mrdoob/three.js/tree/r180), [GLTFLoader](https://threejs.org/docs/pages/GLTFLoader.html), [OrbitControls](https://threejs.org/docs/pages/OrbitControls.html) dan [GaussianSplats3D 0.4.7, MIT](https://github.com/mkkellogg/GaussianSplats3D/tree/v0.4.7).
- [Brush 0.3.0](https://github.com/ArthurBrussee/brush/tree/v0.3.0), [Apache 2.0](https://github.com/ArthurBrussee/brush/blob/v0.3.0/LICENSE). Dukungan perangkat dan performa berasal dari pengembang. [Pemisahan evaluasi](https://github.com/ArthurBrussee/brush/blob/v0.3.0/crates/brush-dataset/src/config.rs).
- [Depth Anything 3, prapublikasi arXiv](https://arxiv.org/abs/2511.10647), [bobot DA3 Small, Apache 2.0](https://huggingface.co/depth-anything/DA3-SMALL) dan [depth-anything.cpp, MIT](https://github.com/localai-org/depth-anything.cpp). Klaim penulis belum divalidasi pada sampel ini. Tidak ada versi runtime DA3 yang dipilih.
- [Akhir dukungan Python 3.6](https://www.python.org/downloads/release/python-369/), [citra Python ARM64](https://github.com/docker-library/official-images/blob/master/library/python), [lisensi PSF](https://docs.python.org/3/license.html), [Tornado 6.6.2, Apache 2.0](https://pypi.org/project/tornado/6.6.2/) dan [HTTPS Tornado](https://www.tornadoweb.org/en/stable/httpserver.html).
- [SQLite domain publik](https://www.sqlite.org/copyright.html), [komit atomik](https://www.sqlite.org/atomiccommit.html), [hash Web Crypto](https://developer.mozilla.org/en-US/docs/Web/API/SubtleCrypto/digest), [unggahan aman OWASP](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html), [isolasi jaringan Docker](https://docs.docker.com/engine/network/drivers/none/) dan [seccomp](https://docs.docker.com/engine/security/seccomp/).
