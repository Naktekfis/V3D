# Rencana induk Vt3D (Video to 3D)

Tujuan: aplikasi HP yang jadi dan bisa dipakai dari awal sampai akhir. Rekam benda, beri nama, model 3D-nya muncul di HP. Aturan teknis ada di `KONTRAK.md`.

## Alur pengguna
1. Buka aplikasi, tekan Rekam, kelilingi benda dua kali pada dua ketinggian.
2. Beri nama, pilih Cepat atau Detail, simpan. Boleh langsung ditinggal.
3. Aplikasi mengunggah sendiri: di rumah lewat LAN, di luar lewat VPN Tailscale. Bawaannya hanya lewat WiFi; data seluler harus diizinkan di Pengaturan karena satu rekaman bisa ratusan MB.
4. Server di Jetson menyimpan dan mengantre. Cepat dan Detail sama-sama dikerjakan Jetson. Laptop hanya cadangan yang bisa dinyalakan manual.
5. Notifikasi "Siap". Model diunduh, bisa diputar tanpa internet dan dibagikan.

## Alur sistem
```mermaid
flowchart LR
  A[APK di HP] -->|LAN atau Tailscale, HTTPS 8443| S[Server di Jetson]
  S --> Q[(Antrean + berkas)]
  Q -->|Cepat| WJ[Worker Jetson]
  Q -->|Detail| WJ
  WJ --> P[Pipeline yang sama di Docker]
  WL --> P
  P -->|GLB + metrik| S --> A
```

## Tahap dan syarat lulus
| Tahap | Isi | Lulus bila |
|---|---|---|
| 0 Rencana | Tiap bagian menulis rencana, membaca dokumentasi resmi, menandai asumsi | `.laporan/<bagian>-rencana.md` ada dan tidak bertentangan dengan kontrak |
| 1 Bagian | Pipeline, server, APK, uji Jetson; masing-masing teruji sendiri | Uji di lingkungan yang sesuai, ada perintah dan angka |
| 2 Penelaahan | Agen lain mencari cacat di keamanan, kehilangan data, dan hasil 3D | Temuan tinggi sudah diperbaiki dan diuji ulang |
| 3 Pasang | Server dan worker di Jetson | 8080 lama tetap sehat, layanan hidup lagi setelah restart container |
| 4 Ujung ke ujung | APK di emulator ke server Jetson asli, dua preset | Model dari video nyata terbuka di aplikasi |
| 5 VPN | Tailscale di container Jetson | Perlu login pengguna sekali di Jetson dan HP |
| 6 HP asli | Pengguna memasang APK di A14 | QC pengguna |

## Asumsi, cara menguji, dan alternatif
| Asumsi | Diuji dengan | Kalau salah |
|---|---|---|
| Jetson kuat untuk preset Cepat | Ukur waktu, RAM, suhu di Jetson asli | Turunkan resolusi dan jumlah segitiga (low poly); lalu kedalaman di laptop; terakhir semua di laptop |
| Benda bisa dipisah dari alas tanpa penanda | Data sintetis dengan bentuk asli yang diketahui | Simpan benda bersama sebagian alas, beri peringatan |
| Unggah tahan putus | Matikan jaringan dan proses di emulator | Unggah ulang per berkas |
| Penampil lancar di Mali-G52 | Baru terbukti di HP asli | Atlas 1024 px dan segitiga lebih sedikit |
| Docker lama di Jetson bisa menjalankan citra baru | Uji thread dan layanan kecil | Citra dasar lebih lama |
| Tailscale mode userspace meneruskan ke port 8443 | Uji dari jaringan lain setelah login | WireGuard, atau rute Cloudflare baru atas izin pengguna |

## Kompromi yang boleh diambil
Video diperkecil, jumlah frame dikurangi, mesh low poly, atau tekstur diperkecil boleh, asalkan tercatat di `metrics.json` (`compromises`) dan terlihat di aplikasi. Yang tidak boleh: bentuk karangan, atau menyebut hasil bagus tanpa bukti.

## VPN
Container resmi `tailscale/tailscale` versi tetap (arm64 tersedia, versi stabil saat dicek 1.106.6). Mode userspace adalah bawaan, jadi tidak perlu mengubah jaringan Jetson. `tailscale serve --bg --tcp=8443 tcp://localhost:8443` meneruskan TCP apa adanya, jadi TLS dan sidik jari sertifikat tetap milik server kita. Status login disimpan di volume lewat `TS_STATE_DIR`.
Sumber: https://tailscale.com/docs/features/containers/docker/docker-params , https://tailscale.com/kb/1242/tailscale-serve
