# Deployment dengan Dokploy

Produksi dikelola melalui Dokploy. Development lokal menggunakan Flock atau layanan lokal terpisah; Compose utama dan konfigurasi devcontainer sudah dihapus.

## Layanan produksi

Project **Wisata Penglipuran**, environment **production**, berisi:

| Layanan | Jenis | Proses |
|---|---|---|
| `web` | Application | Laravel Octane / FrankenPHP, port 80 |
| `queue` | Application | `php artisan queue:work --verbose --tries=3 --timeout=90` |
| `reverb` | Application | `php artisan reverb:start --host=0.0.0.0 --port=8081` |
| `infrastructure` | Compose | MySQL, Redis, OpenRouteService, LibreTranslate |

Ketiga Application menggunakan repository dan branch `main` yang sama, build type **Dockerfile**, file `Dockerfile`, context `.`. Perbedaan layanan terletak pada proses yang dijalankan. Konfigurasi Compose infrastruktur tersimpan di Dokploy, dengan source **Raw**.

Untuk queue dan Reverb, Command di Dokploy adalah `docker-entrypoint.sh`; Arguments berisi perintah PHP masing-masing. Ini mempertahankan persiapan direktori oleh entrypoint sebelum proses dijalankan.

## Update aplikasi

1. Pastikan CI lolos sebelum merge ke `main`.
2. Dokploy dengan Auto Deploy aktif akan membangun dan memperbarui Application yang terhubung ke branch tersebut.
3. Periksa Deployments, Logs, dan status health masing-masing layanan di Dokploy.
4. Perubahan Environment memerlukan redeploy agar diterapkan ke container.

Untuk perubahan infrastruktur, edit dan deploy Compose `infrastructure` di Dokploy. Image saat migrasi menggunakan `pull_policy: never`; upgrade image dilakukan secara terpisah dan terencana.

Jangan menjalankan stack Compose lama dari arsip pada VPS karena dapat mengakses penyimpanan produksi yang sama dengan layanan Dokploy.

## Environment

Simpan konfigurasi bersama di **Project Environment** Dokploy, lalu referensikan secara eksplisit pada environment setiap service, misalnya `DB_HOST="${{project.DB_HOST}}"`. Pertahankan `APP_KEY`, kredensial database, password Redis, serta kredensial Reverb yang sudah digunakan. Password root MySQL hanya disimpan pada service infrastructure.

Pengaturan koneksi produksi saat migrasi:

```env
APP_URL=https://smartedutourism.com
GOOGLE_REDIRECT_URI=https://smartedutourism.com/auth/google/callback
DB_HOST=wisata-penglipuran-db
REDIS_HOST=wisata-penglipuran-redis
REDIS_CLIENT=phpredis
CACHE_STORE=redis
SESSION_DRIVER=redis
QUEUE_CONNECTION=redis
REDIS_QUEUE_RETRY_AFTER=150
ORS_BASE_URL=http://wisata-penglipuran-ors:8082
LIBRETRANSLATE_URL=http://wisata-penglipuran-libretranslate:5000
REVERB_HOST=wisata-penglipuran-reverb-ciydfh
REVERB_PORT=8081
REVERB_SCHEME=http
DEPLOYMENT_HEALTH_CHECKS=true
```

`REVERB_HOST` adalah nama service internal Dokploy; perbarui jika service dibuat ulang dengan nama berbeda. Browser menggunakan domain publik melalui HTTPS/WSS.

Atur `DEPLOY_PREPARE=true` untuk web dan `false` untuk queue/Reverb. Persiapan web membuat cache config, route, view, dan event; tidak menjalankan migration.

## Migration dan rollback

Migration belum dijalankan otomatis oleh konfigurasi Dokploy saat ini. Jalankan sekali melalui Terminal layanan web ketika rilis membutuhkannya:

```bash
php /var/www/artisan migrate:status --no-interaction
php /var/www/artisan migrate --force --no-interaction
```

Rencanakan migration agar kompatibel dengan versi aplikasi yang masih melayani request selama rolling update. Jangan menjalankan migration destruktif atau seeder secara otomatis saat setiap replica menyala. Gunakan backup sebelum perubahan data berisiko.

Rollback aplikasi dilakukan melalui Dokploy. Rollback image tidak membatalkan migration database.

## Health check, domain, dan scheduler

- Web: `curl -fsS --max-time 5 http://127.0.0.1/up`. Dengan `DEPLOYMENT_HEALTH_CHECKS=true`, endpoint juga memeriksa database dan Redis.
- Queue: periksa bahwa PID 1 menjalankan `artisan queue:work`.
- Reverb: periksa proses `artisan reverb:start` dan koneksi TCP ke port 8081.
- Web memakai update order **Start First** dengan failure action **Rollback**.
- Queue dan Reverb memakai **Stop First**; koneksi WebSocket dapat terputus dan tersambung kembali saat Reverb diperbarui.
- Domain utama `smartedutourism.com` diarahkan ke web port 80 melalui Traefik Dokploy. HTTPS aktif; `www.smartedutourism.com` dan domain aplikasi sebelumnya memakai redirect permanen ke domain utama dengan path dan query tetap dipertahankan.
- Google OAuth harus mengizinkan callback `https://smartedutourism.com/auth/google/callback`. Session browser tidak dibagi dengan domain lama, sehingga pengguna perlu login kembali.
- Path `/app` diarahkan ke Reverb port 8081 dengan Strip Path nonaktif; prefix ini juga mencakup `/apps` untuk broadcast API.

Scheduled Task pada Application web menjalankan perintah berikut setiap menit (`* * * * *`), timezone `Asia/Makassar`:

```bash
php /var/www/artisan schedule:run --no-interaction
```

Nonaktifkan cron lama agar scheduler tidak berjalan ganda.

## Penyimpanan yang harus dipertahankan

Deployment Dokploy memakai kembali data produksi sebelum migrasi:

| Data | Penyimpanan |
|---|---|
| MySQL | `wisata-penglipuran_penglipuran-db-data` |
| Upload aplikasi | `wisata-penglipuran_penglipuran-storage` |
| Redis | `wisata-penglipuran_penglipuran-redis-data` |
| Model LibreTranslate | `wisata-penglipuran_penglipuran-libretranslate-models` |
| Konfigurasi dan graph ORS | `/var/www/wisata-penglipuran/openrouteservice/{config,files,graphs,logs}` |

Volume MySQL, Redis, dan model terjemahan dideklarasikan sebagai **external** dalam Compose Dokploy. Web dan queue memasang volume upload yang sama; masing-masing menggunakan volume framework tersendiri.

Jangan hapus volume tersebut atau direktori ORS pada VPS. Jangan menjalankan dua container MySQL bersamaan dengan volume database yang sama. Container lama yang sudah dihentikan tidak diperlukan untuk operasi rutin, tetapi penyimpanannya masih digunakan.

Backup sebelum migrasi tersimpan di `/root/penglipuran-backup-20261201-235149`. Pertahankan backup sesuai kebutuhan pemulihan; mengganti container bukan pengganti backup data.

## Development lokal dan CI

Gunakan Flock untuk aplikasi, PHP, MySQL, dan Redis lokal; jalankan `npm run dev` untuk aset. `.env.example` memakai alamat layanan lokal. ORS lokal tetap dapat dijalankan melalui `start-ors.sh` dan Compose terpisah di `openrouteservice/`. Jangan gunakan kredensial atau volume produksi untuk pengujian.

Sinkronisasi i18n memakai layanan LibreTranslate yang sudah berjalan pada `LIBRETRANSLATE_URL`. CLI tidak menyalakan atau menghentikan container. Script backup/restore Compose lama juga dihapus; kelola backup database melalui Dokploy dan pertahankan cadangan data yang sudah dibuat.

CI menjalankan tes Laravel, tes CLI i18n, serta pemeriksaan container: sintaks dan ShellCheck entrypoint, build image, validasi Caddy, serta smoke test Octane dengan SQLite dan Redis sementara. CI tidak mengakses VPS atau database produksi.
