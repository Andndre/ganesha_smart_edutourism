{{-- IDLE PANEL: Default instructions & filters --}}
<div id="panel-idle" class="rounded-2xl border border-gray-100 bg-white p-6 shadow-sm space-y-5">
    <div>
        <h2 class="font-semibold text-charcoal flex items-center gap-2">
            <svg class="h-5 w-5 text-primary" fill="none" viewBox="0 0 24 24" stroke="currentColor"
                stroke-width="2">
                <path stroke-linecap="round" stroke-linejoin="round"
                    d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
            </svg>
            Panduan Navigasi Peta
        </h2>
        <p class="mt-2 text-xs text-gray-500 leading-relaxed">
            1. <strong>Klik area kosong</strong> pada peta untuk meletakkan pin baru dan menambahkan data
            lokasi.<br>
            2. <strong>Klik marker/penanda</strong> yang sudah ada untuk melihat detail, mengubah informasi,
            atau menyeret (drag) lokasinya.<br>
            3. <strong>Gunakan filter</strong> di bawah untuk menyaring tampilan penanda di peta.
        </p>
    </div>

    <div id="tour-filters" class="border-t border-gray-100 pt-4">
        <h3 class="text-xs font-bold text-gray-500 uppercase tracking-wider mb-3">Filter Kategori Peta</h3>
        <div class="space-y-2.5">
            <label class="flex items-center gap-2.5 cursor-pointer select-none">
                <input type="checkbox" id="filter-cultural" checked
                    class="rounded border-gray-300 text-primary focus:ring-primary h-4.5 w-4.5"
                    onchange="filterMarkers()">
                <span class="bg-primary h-3.5 w-3.5 rounded-full"></span>
                <span class="text-xs font-semibold text-gray-700">Objek Budaya (<span
                        id="count-cultural">0</span>)</span>
            </label>
            <label class="flex items-center gap-2.5 cursor-pointer select-none">
                <input type="checkbox" id="filter-umkm" checked
                    class="rounded border-gray-300 text-primary focus:ring-primary h-4.5 w-4.5"
                    onchange="filterMarkers()">
                <span class="h-3.5 w-3.5 rounded-full" style="background-color: #8B5CF6"></span>
                <span class="text-xs font-semibold text-gray-700">UMKM / Toko (<span
                        id="count-umkm">0</span>)</span>
            </label>
            <label class="flex items-center gap-2.5 cursor-pointer select-none">
                <input type="checkbox" id="filter-facility" checked
                    class="rounded border-gray-300 text-primary focus:ring-primary h-4.5 w-4.5"
                    onchange="filterMarkers()">
                <span class="h-3.5 w-3.5 rounded-full" style="background-color: #3B82F6"></span>
                <span class="text-xs font-semibold text-gray-700">Fasilitas Umum (<span
                        id="count-facility">0</span>)</span>
            </label>
            <label class="flex items-center gap-2.5 cursor-pointer select-none">
                <input type="checkbox" id="filter-toilet" checked
                    class="rounded border-gray-300 text-primary focus:ring-primary h-4.5 w-4.5"
                    onchange="filterMarkers()">
                <span class="h-3.5 w-3.5 rounded-full" style="background-color: #0E7490"></span>
                <span class="text-xs font-semibold text-gray-700">Toilet (<span
                        id="count-toilet">0</span>)</span>
            </label>
        </div>
    </div>

    <div class="border-t border-gray-100 pt-4 space-y-3">
        <h3 class="text-xs font-bold text-gray-500 uppercase tracking-wider">Bulk Import Objek Budaya (Excel)</h3>
        <p class="text-[11px] text-gray-500 leading-relaxed">
            Gunakan fitur ini untuk menambahkan banyak lokasi objek budaya sekaligus menggunakan berkas Excel (.xlsx).
        </p>
        <div class="flex flex-col gap-2">
            <a href="{{ route('admin.cultural-objects.import-template') }}" 
                class="flex w-full items-center justify-center gap-2 rounded-xl border border-gray-200 bg-gray-50 hover:bg-gray-100 px-4 py-2.5 text-xs font-semibold text-charcoal transition-all active:scale-95">
                <svg class="h-4 w-4 text-gray-500" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
                </svg>
                Unduh Template Excel
            </a>
            
            <form id="import-xlsx-form" action="{{ route('admin.cultural-objects.import-xlsx') }}" method="POST" enctype="multipart/form-data" class="space-y-2">
                @csrf
                <div class="relative flex items-center justify-center rounded-xl border-2 border-dashed border-gray-200 bg-white p-4 hover:border-primary/50 transition-colors">
                    <input type="file" name="file" accept=".xlsx" required
                        class="absolute inset-0 cursor-pointer opacity-0"
                        onchange="document.getElementById('import-file-name').textContent = this.files[0] ? this.files[0].name : 'Pilih file Excel (.xlsx)';" />
                    <div class="text-center space-y-1">
                        <svg class="mx-auto h-6.5 w-6.5 text-gray-500" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
                            <path stroke-linecap="round" stroke-linejoin="round" d="M9 13h6m-3-3v6m5 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                        </svg>
                        <span id="import-file-name" class="block text-[11px] font-semibold text-gray-500">Pilih file Excel (.xlsx)</span>
                    </div>
                </div>
                <div class="relative flex items-center justify-center rounded-xl border-2 border-dashed border-gray-200 bg-gray-50/50 p-3 hover:border-primary/50 transition-colors">
                    <input type="file" name="assets[]" accept=".glb,.usdz,.webp,.jpg,.jpeg,.png,.gif" multiple
                        class="absolute inset-0 cursor-pointer opacity-0"
                        onchange="const label = document.getElementById('import-assets-name'); const warn = document.getElementById('import-assets-warning'); if (!this.files.length) { label.textContent = 'Opsional: pilih file .glb / .usdz / foto'; warn.classList.add('hidden'); return; } let total = 0; for (const f of this.files) total += f.size; const mb = (total / 1048576).toFixed(1); label.textContent = `${this.files.length} file media dipilih (${mb} MB)`; warn.classList.toggle('hidden', total <= 100 * 1048576 && this.files.length <= 19);" />
                    <div class="text-center space-y-0.5">
                        <span id="import-assets-name" class="block text-[11px] font-semibold text-gray-500">Opsional: pilih file .glb / .usdz / foto</span>
                        <span class="block text-[10px] text-gray-400">Dicocokkan otomatis dengan kolom File GLB / USDZ / Foto</span>
                    </div>
                </div>
                <p id="import-assets-warning" class="hidden rounded-lg bg-amber-50 border border-amber-200 px-2.5 py-1.5 text-[10px] text-amber-800">
                    Total ukuran &gt; 100 MB atau &gt; 19 file. Disarankan bagi bertahap (maks 12–15 file 3D per batch) agar tidak kena batas upload PHP.
                </p>

                <div id="import-progress-box" class="hidden rounded-xl border border-gray-200 bg-gray-50 p-3 space-y-1.5">
                    <div class="flex items-center justify-between text-[11px] font-semibold text-gray-700">
                        <span id="import-progress-label">Mengunggah...</span>
                        <span id="import-progress-pct">0%</span>
                    </div>
                    <div class="h-2 w-full overflow-hidden rounded-full bg-gray-200">
                        <div id="import-progress-bar" class="h-full bg-primary transition-all duration-150" style="width: 0%"></div>
                    </div>
                    <p id="import-progress-detail" class="text-[10px] text-gray-500"></p>
                </div>

                <div id="import-result-box" class="hidden rounded-xl border p-3 text-[11px] space-y-1.5"></div>

                <button type="submit" id="import-submit-btn"
                    class="bg-primary hover:bg-primary-600 disabled:opacity-60 disabled:cursor-not-allowed shadow-primary/10 flex w-full items-center justify-center gap-2 rounded-xl py-2.5 text-xs font-semibold text-white shadow-lg transition-all active:scale-95">
                    <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
                        <path stroke-linecap="round" stroke-linejoin="round" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12" />
                    </svg>
                    <span id="import-submit-label">Unggah & Import Data</span>
                </button>
            </form>
            <script>
                (function () {
                    const form = document.getElementById('import-xlsx-form');
                    if (!form || form.dataset.bound) return;
                    form.dataset.bound = '1';

                    const box = document.getElementById('import-progress-box');
                    const bar = document.getElementById('import-progress-bar');
                    const label = document.getElementById('import-progress-label');
                    const pctEl = document.getElementById('import-progress-pct');
                    const detail = document.getElementById('import-progress-detail');
                    const resultBox = document.getElementById('import-result-box');
                    const submitBtn = document.getElementById('import-submit-btn');
                    const submitLabel = document.getElementById('import-submit-label');

                    function showResult(type, title, warning) {
                        resultBox.className = 'rounded-xl border p-3 text-[11px] space-y-1.5 ' + (
                            type === 'success'
                                ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
                                : 'bg-red-50 border-red-200 text-red-800'
                        );
                        resultBox.innerHTML = '';
                        const p = document.createElement('p');
                        p.className = 'font-semibold';
                        p.textContent = title;
                        resultBox.appendChild(p);
                        if (warning) {
                            const w = document.createElement('p');
                            w.className = 'text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-2 py-1';
                            w.textContent = warning;
                            resultBox.appendChild(w);
                        }
                        if (type === 'success') {
                            const btn = document.createElement('button');
                            btn.type = 'button';
                            btn.className = 'mt-1 inline-flex items-center rounded-lg bg-emerald-600 px-2.5 py-1 text-[10px] font-semibold text-white hover:bg-emerald-700';
                            btn.textContent = 'Muat ulang peta';
                            btn.onclick = () => window.location.reload();
                            resultBox.appendChild(btn);
                        }
                    }

                    form.addEventListener('submit', function (e) {
                        e.preventDefault();
                        const fd = new FormData(form);

                        submitBtn.disabled = true;
                        submitLabel.textContent = 'Mengunggah...';
                        resultBox.classList.add('hidden');
                        box.classList.remove('hidden');
                        bar.classList.remove('animate-pulse');
                        bar.style.width = '0%';
                        pctEl.textContent = '0%';
                        label.textContent = 'Mengunggah file...';
                        detail.textContent = 'Jangan tutup tab ini sampai selesai.';

                        const xhr = new XMLHttpRequest();
                        xhr.open('POST', form.action, true);
                        xhr.timeout = 300000;
                        xhr.setRequestHeader('Accept', 'application/json');
                        xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');

                        xhr.upload.onprogress = function (ev) {
                            if (!ev.lengthComputable) return;
                            const pct = Math.min(100, Math.round((ev.loaded / ev.total) * 100));
                            const loadedMB = (ev.loaded / 1048576).toFixed(1);
                            const totalMB = (ev.total / 1048576).toFixed(1);
                            bar.style.width = pct + '%';
                            pctEl.textContent = pct + '%';
                            detail.textContent = `${loadedMB} MB / ${totalMB} MB terunggah`;
                            if (pct >= 100) {
                                label.textContent = 'Memproses Excel & menyimpan data...';
                                bar.classList.add('animate-pulse');
                            }
                        };

                        xhr.onload = function () {
                            bar.classList.remove('animate-pulse');
                            submitBtn.disabled = false;
                            submitLabel.textContent = 'Unggah & Import Data';

                            let data = null;
                            try { data = JSON.parse(xhr.responseText); } catch (_) {}

                            if (xhr.status >= 200 && xhr.status < 300 && data && data.status === 'success') {
                                bar.style.width = '100%';
                                pctEl.textContent = '100%';
                                label.textContent = 'Selesai';
                                showResult('success', data.message, data.warning);
                                return;
                            }

                            if (xhr.status === 413) {
                                label.textContent = 'Gagal';
                                showResult('error', 'Ukuran upload melebihi batas server (HTTP 413). Kurangi jumlah file dalam batch ini.');
                                return;
                            }

                            let errMsg = data?.message || `Gagal mengunggah (HTTP ${xhr.status}).`;
                            if (data?.errors) {
                                const firstErr = Object.values(data.errors).flat()[0];
                                if (firstErr) errMsg = firstErr;
                            }
                            label.textContent = 'Gagal';
                            showResult('error', errMsg);
                        };

                        xhr.onerror = function () {
                            bar.classList.remove('animate-pulse');
                            submitBtn.disabled = false;
                            submitLabel.textContent = 'Unggah & Import Data';
                            label.textContent = 'Koneksi terputus';
                            showResult('error', 'Koneksi terputus saat mengunggah. Coba kurangi jumlah file per batch.');
                        };

                        xhr.ontimeout = function () {
                            bar.classList.remove('animate-pulse');
                            submitBtn.disabled = false;
                            submitLabel.textContent = 'Unggah & Import Data';
                            label.textContent = 'Timeout';
                            showResult('error', 'Upload melebihi batas waktu 5 menit. Bagi file menjadi batch lebih kecil.');
                        };

                        xhr.send(fd);
                    });
                })();
            </script>
        </div>
    </div>
</div>
