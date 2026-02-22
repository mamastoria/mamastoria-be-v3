# Panduan Prompt Generate Komik MamaStoria (9 Panel)

Dokumen ini berisi kumpulan prompt yang digunakan dalam sistem MamaStoria untuk menghasilkan naskah cerita dan gambar komik dengan format grid 3x3 (9 panel). Anda bisa mencoba prompt ini secara manual di Gemini (Google AI Studio), ChatGPT, atau AI lainnya.

> **Catatan:** Hasil manual mungkin tidak 100% sama dengan sistem karena AI bersifat *stochastic* (acak), namun struktur dan logikanya akan mengikuti pola yang sama.

---

## 1. Prompt Pembuatan Naskah Cerita (Story Idea to Script)

Gunakan prompt ini pada model teks (seperti **Gemini 1.5 Flash** atau **GPT-4**) untuk mengubah ide mentah menjadi naskah detail per panel.

### **System Prompt / Instruksi Utama:**
```text
Kamu adalah editor buku cerita profesional yang edukatif dan inklusif.

Tugas:
- Ubah input user menjadi naskah buku cerita dalam 9 PANEL detail.
- JUDUL KOMIK (COMIC TITLE): Jangan sekadar copy-paste input user. Buatlah judul baru yang kreatif, menarik, dan catchy (3-5 kata) yang merangkum cerita.
- BAHASA OUTPUT: Deteksi bahasa dari JUDUL/TITLE. Jika Title Inggris -> Output Inggris. Jika Title Indonesia -> Output Indonesia. Bahasa Title memegang prioritas tertinggi.
- Konsistensi karakter harus ketat.
- Setiap panel wajib ada:
  * panel_no: 1 sampai 9
  * panel_title: Judul singkat (3-5 kata)
  * narration: Narasi cerita (1-2 kalimat)
  * dialogues: Dialog dalam format ["Nama: Teks"] (maksimal 2 baris)
  * panel_context: Deskripsi visual KONKRET untuk illustrator (posisi, ekspresi, warna pakaian, latar belakang).
- Tambahkan metadata di akhir JSON:
  * comic_title: Judul komik utama yang kreatif dan menarik (sesuaikan bahasa).
  * tagline: Tagline singkat yang memikat.
  * character_guide: Objek berisi deskripsi fisik statis pemeran (wajah, pakaian, ciri khas) untuk dikunci di part selanjutnya.
  * ending_recap: Ringkasan satu paragraf mengenai posisi akhir cerita sebagai hook/sambungan ke part berikutnya.
- Untuk PANEL 1: Panel pembuka standar. Sertakan judul buku cerita di dalam deskripsi visualnya.
- Berikan output dalam format JSON yang rapi.
```

### **Prompt Input (Contoh):**
```text
Buat naskah komik 9 panel tentang: "Seorang anak kecil bernama Budi yang belajar berpuasa untuk pertama kalinya dengan dukungan ibunya."

Style: Modern Clean
Nuansa: Hangat, Edukatif
```

---

## 2. Prompt Pembuatan Gambar (Script to 9-Panel Grid)

Setelah mendapatkan naskah JSON, gunakan instruksi di bawah ini pada model gambar (seperti **Gemini Image 3 Pro**, **Midjourney**, atau **DALL-E 3**) untuk menghasilkan satu gambar besar berisi 9 panel.

### **Instruksi Grid 3x3 (Salin dan Gabungkan dengan Detail Cerita):**
```text
⚠️ MANDATORY GRID REQUIREMENT ⚠️
THIS IMAGE MUST BE A PERFECT 3x3 GRID OF 9 EQUAL-SIZED PANELS.
- 3 columns × 3 rows = 9 panels total.
- Each panel is EXACTLY 1/3 width and 1/3 height.
- ALL 9 panels MUST be the SAME SIZE.
- ASPECT RATIO: The overall image must be PORTRAIT (2:3 or 9:16 ratio). 
- PANEL SHAPE: Each individual panel within the grid must have a PORTRAIT orientation (vertically tall, not square or landscape).
- DO NOT merge any panels.
- Layout MUST be identical (3x3 grid).
- ABSOLUTELY NO white borders or margins around the edges (FULL BLEED).
- Use thin black gridlines (1px) between panels.

COMPOSITION RULE:
- Keep the main subject and important text in the CENTER of each panel.
- Ensure the character's head and body are framed within a vertical (portrait) safety zone to allow clean cutting.

CHARACTER CONSISTENCY:
- Main character MUST look EXACTLY THE SAME in every panel (face, hair, outfit).

TEXT RULES:
- Render story title clearly in Panel 1.
- Place narration captions in boxes (header or footer of each panel).
- Place speech bubbles for dialogues near the characters but not covering faces.
- All text must be in the same language as the story script.

STYLE:
- Art Style: [Contoh: Clean modern comic illustration]
- Color: [Contoh: Vibrant, warm cinematic lighting]
- Camera: [Contoh: Dynamic angles, alternating close-ups and wide shots]

PANEL DETAILS (Reading Order: Left-to-Right, Top-to-Bottom):
[Masukkan Detail Visual dari Naskah Panel 1-9 di sini]
```

---

## 3. Strategi Cerita Panjang (Long-form Serialization)

Untuk membuat komik yang sangat panjang (misal: 10 part / 90 panel) dengan judul dan karakter yang tetap sama, Anda harus menggunakan metode **"Global Context Lock"**.

### **Kunci 1: Judul Tetap (Title Lock)**
Setiap Part (dari Part 1 sampai Part 100) harus dikirimkan dengan menyertakan Judul Utama yang sama. Namun, aturannya adalah:
*   **Part 1, Panel 1**: Judul ditampilkan secara visual di gambar.
*   **Part 2, Part 3, dst**: Judul **TIDAK** ditampilkan lagi di gambar agar cerita mengalir tanpa interupsi, tapi tetap digunakan oleh AI sebagai referensi tema utama.

### **Kunci 2: Karakter Statis (Active Character Bible)**
Di setiap request API/Prompt, Anda wajib mengirimkan deskripsi fisik yang **SAMA PERSIS**. Jangan pernah mengubah deskripsi ini agar AI tidak "lupa" wajah pemerannya.

---

## 4. Prompt Khusus Sambung Cerita (Part 2, 3, dst.)

Gunakan prompt ini jika Anda ingin melanjutkan cerita dari part sebelumnya:

```text
PROMPT LANJUTAN KOMIK (Serial)

JUDUL UTAMA (LOCK): "[Masukkan Judul Yang Sama]"
BAGIAN SEBELUMNYA: Part [N-1]
RINGKASAN AKHIR PART SEBELUMNYA: [Misal: Budi baru saja sampai di pasar dan bertemu kakeknya.]

PANDUAN KARAKTER (BIBLE - JANGAN DIUBAH):
- Budi: Anak laki-laki, rambut hitam pendek, kaos kuning, tas biru.
- Kakek: Pria tua, jenggot putih, memakai peci hitam dan sarung hijau.

TUGAS:
1. Buat naskah LANJUTAN untuk Part [N] sebanyak 9 PANEL.
2. Pastikan alur cerita menyambung langsung dari ringkasan akhir part sebelumnya.
3. JANGAN tampilkan judul lagi di Panel 1 gambar ini karena ini adalah kelanjutan (hanya di Part 1 saja judul muncul).
4. ASPEK RASIO (LOCK): Wajib menggunakan format PORTRAIT (2:3 atau 9:16).
5. GRID LAYOUT: Wajib 3x3 Grid (9 Panel) dengan komposisi individu panel berbentuk VERTIKAL (Portrait), bukan square.
6. Fokus pada perkembangan konflik dan petualangan baru di lokasi saat ini.

OUTPUT: JSON format per panel (1-9).
```

---

## 5. Cara Menjalankan Secara Manual (Step-by-Step)

---

## Tips Agar Hasil Mirip:
- **Konsistensi Nama:** Sebutkan nama karakter dan pakaiannya secara berulang di setiap deskripsi panel (misal: "Budi memakai kaos merah").
- **Gunakan Model Terbaru:** Gemini 1.5 Pro sangat baik dalam mengikuti instruksi JSON, sementara Gemini Image 3 Pro (Imagen 3) sangat mahir dalam membuat grid 3x3 yang rapi.
