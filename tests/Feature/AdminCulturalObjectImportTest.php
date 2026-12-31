<?php

namespace Tests\Feature;

use App\Models\ArModel;
use App\Models\CulturalObject;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Http\UploadedFile;
use Illuminate\Support\Facades\Storage;
use PhpOffice\PhpSpreadsheet\Cell\Coordinate;
use PhpOffice\PhpSpreadsheet\Spreadsheet;
use PhpOffice\PhpSpreadsheet\Writer\Xlsx;
use Tests\TestCase;

class AdminCulturalObjectImportTest extends TestCase
{
    use RefreshDatabase;

    private User $adminUser;

    protected function setUp(): void
    {
        parent::setUp();

        app()->setLocale('en');

        // Create an admin user to authenticate
        $this->adminUser = User::factory()->create([
            'name' => 'Admin Test',
            'email' => 'admin@test.com',
            'role' => 'admin',
            'preferred_language' => 'en',
        ]);
    }

    /**
     * Test download template is working.
     */
    public function test_admin_can_download_import_template(): void
    {
        $response = $this->actingAs($this->adminUser)
            ->get(route('admin.cultural-objects.import-template'));

        $response->assertStatus(200);
        $response->assertHeader('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');
        $response->assertHeader('Content-Disposition', 'attachment; filename=template_import_objek_budaya.xlsx');
    }

    /**
     * Test uploading a valid XLSX file works and populates database.
     */
    public function test_admin_can_import_valid_xlsx_file(): void
    {
        Storage::fake('public');

        // 1. Create in-memory XLSX file using PhpSpreadsheet
        $spreadsheet = new Spreadsheet;
        $sheet = $spreadsheet->getActiveSheet();

        $headers = [
            'Nama (ID)',
            'Nama (EN)',
            'Kategori (temple/house/craft/tradition)',
            'Deskripsi Singkat (ID)',
            'Deskripsi Singkat (EN)',
            'Deskripsi Lengkap (ID)',
            'Deskripsi Lengkap (EN)',
            'Latitude',
            'Longitude',
            'Akses Disabilitas (Y/N)',
            'Catatan Aksesibilitas (ID)',
            'Catatan Aksesibilitas (EN)',
            'Marker ID (Opsional)',
        ];

        foreach ($headers as $colIndex => $header) {
            $colLetter = Coordinate::stringFromColumnIndex($colIndex + 1);
            $sheet->setCellValue($colLetter.'1', $header);
        }

        $row1 = [
            'Pura Kehen',
            'Kehen Temple',
            'parahyangan',
            'Pura bersejarah di Bangli',
            'Historical temple in Bangli',
            'Pura Kehen adalah tempat pemujaan leluhur...',
            'Kehen temple is a place of worship...',
            '-8.445123',
            '115.355123',
            'Y',
            'Terdapat ramp landai.',
            'Ramps are available.',
            'MARKER_KEHEN',
        ];

        $row2 = [
            'Baju Barong',
            'Barong Shirt',
            'pawongan',
            'Kerajinan kaos lukis barong',
            'Barong painted t-shirt craft',
            'Kaos lukis khas Bali yang dibuat seniman...',
            'Typical Balinese painted t-shirt made by artists...',
            '-8.451000',
            '115.352000',
            'N',
            'Jalan berbatu kasar.',
            'Rough stone road.',
            '', // Empty marker
        ];

        foreach ($row1 as $colIndex => $value) {
            $colLetter = Coordinate::stringFromColumnIndex($colIndex + 1);
            $sheet->setCellValue($colLetter.'2', $value);
        }

        foreach ($row2 as $colIndex => $value) {
            $colLetter = Coordinate::stringFromColumnIndex($colIndex + 1);
            $sheet->setCellValue($colLetter.'3', $value);
        }

        // Save spreadsheet to temp file
        $tempFile = tempnam(sys_get_temp_dir(), 'xlsx');
        $writer = new Xlsx($spreadsheet);
        $writer->save($tempFile);

        // Create UploadedFile
        $uploadedFile = new UploadedFile(
            $tempFile,
            'import_test.xlsx',
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            null,
            true
        );

        // 2. Post file to import route
        $response = $this->actingAs($this->adminUser)
            ->post(route('admin.cultural-objects.import-xlsx'), [
                'file' => $uploadedFile,
            ]);

        $response->assertRedirect(route('admin.map-manager'));
        $response->assertSessionHas('success');

        // 3. Verify Database records
        $this->assertDatabaseHas('cultural_objects', [
            'slug' => 'kehen-temple',
        ]);

        $object1 = CulturalObject::where('slug', 'kehen-temple')->firstOrFail();
        $this->assertEquals('Kehen Temple', $object1->getTranslation('name', 'en'));
        $this->assertEquals('Pura Kehen', $object1->getTranslation('name', 'id'));
        $this->assertEquals('parahyangan', $object1->category);

        $this->assertNotNull($object1->mapLocation);
        $this->assertEquals(-8.445123, $object1->mapLocation->latitude);
        $this->assertEquals(115.355123, $object1->mapLocation->longitude);
        $this->assertTrue($object1->mapLocation->is_accessible);

        // ArModel check
        $arModel = ArModel::where('ar_marker_id', 'MARKER_KEHEN')->firstOrFail();
        $this->assertEquals('Kehen Temple', $arModel->culturalObject->getTranslation('name', 'en'));
        $this->assertEquals($object1->id, $arModel->cultural_object_id);

        // Object 2 check
        $object2 = CulturalObject::where('slug', 'barong-shirt')->firstOrFail();
        $this->assertEquals('Barong Shirt', $object2->getTranslation('name', 'en'));
        $this->assertFalse($object2->mapLocation->is_accessible);

        // Clean up temp file
        if (file_exists($tempFile)) {
            unlink($tempFile);
        }
    }

    /**
     * Test uploading invalid file format fails validation.
     */
    public function test_admin_cannot_upload_invalid_file_format(): void
    {
        $file = UploadedFile::fake()->create('invalid.txt', 100);

        $response = $this->actingAs($this->adminUser)
            ->post(route('admin.cultural-objects.import-xlsx'), [
                'file' => $file,
            ]);

        $response->assertSessionHasErrors(['file']);
    }

    /**
     * Test importing XLSX with extended columns (place_type, parent, is_detail) and GLB/USDZ assets.
     */
    public function test_admin_can_import_xlsx_with_glb_usdz_and_extended_columns(): void
    {
        Storage::fake('public');

        $parent = CulturalObject::create([
            'name' => ['id' => 'Taman Makam Pahlawan', 'en' => 'Heroes Cemetery'],
            'slug' => 'heroes-cemetery',
            'category' => 'pawongan',
            'place_type' => 'monumen',
            'short_description' => ['id' => 'Area makam', 'en' => 'Cemetery area'],
            'description' => ['id' => 'Deskripsi', 'en' => 'Description'],
        ]);

        $uploadedFile = $this->makeTempXlsx([
            [
                'Makam Kapten Mudita', 'Grave of Captain Mudita', 'Pawongan',
                'Makam pahlawan', 'Grave of hero',
                'Detail makam kapten', 'Captain grave detail',
                '-8.4317', '115.3525', 'Y',
                'Datar', 'Flat', 'AR_MAKAM_KAPTEN',
                'monumen', 'Taman Makam Pahlawan', 'Y',
                'kapten_v1.glb', 'kapten_v1.usdz', 'kapten_mudita.png',
            ],
        ]);

        $glb = UploadedFile::fake()->create('kapten_v1.glb', 500, 'model/gltf-binary');
        $usdz = UploadedFile::fake()->create('kapten_v1.usdz', 1000, 'model/vnd.usdz+zip');
        $photo = UploadedFile::fake()->image('kapten_mudita.png', 800, 800);

        try {
            $response = $this->actingAs($this->adminUser)
                ->post(route('admin.cultural-objects.import-xlsx'), [
                    'file' => $uploadedFile,
                    'assets' => [$glb, $usdz, $photo],
                ]);

            $response->assertRedirect(route('admin.map-manager'));
            $response->assertSessionHas('success');
            $response->assertSessionMissing('warning');

            $object = CulturalObject::where('slug', 'grave-of-captain-mudita')->firstOrFail();
            $this->assertEquals('pawongan', $object->category);
            $this->assertEquals('monumen', $object->place_type);
            $this->assertEquals($parent->id, $object->parent_id);
            $this->assertTrue($object->is_detail);
            $this->assertCount(1, $object->historical_images ?? []);
            Storage::disk('public')->assertExists($object->historical_images[0]);

            $arModel = $object->arModel()->firstOrFail();
            $this->assertEquals('AR_MAKAM_KAPTEN', $arModel->ar_marker_id);
            $this->assertNotNull($arModel->model_3d_path);
            $this->assertNotNull($arModel->model_3d_usdz_path);
            Storage::disk('public')->assertExists($arModel->model_3d_path);
            Storage::disk('public')->assertExists($arModel->model_3d_usdz_path);
        } finally {
            @unlink($uploadedFile->getRealPath());
        }
    }

    /**
     * Test invalid category fails loudly and rolls back earlier rows.
     */
    public function test_invalid_category_rolls_back_entire_import(): void
    {
        Storage::fake('public');

        $uploadedFile = $this->makeTempXlsx([
            ['Objek Valid', 'Valid Object', 'pawongan', 'Singkat', 'Short', 'Desc', 'Desc', '', '', 'Y', '', '', ''],
            ['Objek Salah', 'Invalid Object', 'salah_kategori', 'Singkat', 'Short', 'Desc', 'Desc', '', '', 'Y', '', '', ''],
        ]);

        try {
            $response = $this->actingAs($this->adminUser)
                ->post(route('admin.cultural-objects.import-xlsx'), [
                    'file' => $uploadedFile,
                ]);

            $response->assertRedirect(route('admin.map-manager'));
            $response->assertSessionHas('error');
            $this->assertDatabaseMissing('cultural_objects', ['slug' => 'valid-object']);
            $this->assertDatabaseMissing('cultural_objects', ['slug' => 'invalid-object']);
        } finally {
            @unlink($uploadedFile->getRealPath());
        }
    }

    /**
     * Test short description over 255 characters fails cleanly.
     */
    public function test_short_description_over_255_chars_rolls_back_import(): void
    {
        $uploadedFile = $this->makeTempXlsx([
            ['Objek Panjang', 'Long Object', 'parahyangan', str_repeat('a', 256), 'Short', 'Desc', 'Desc', '', '', 'Y', '', '', ''],
        ]);

        try {
            $response = $this->actingAs($this->adminUser)
                ->post(route('admin.cultural-objects.import-xlsx'), [
                    'file' => $uploadedFile,
                ]);

            $response->assertRedirect(route('admin.map-manager'));
            $response->assertSessionHas('error');
            $this->assertDatabaseMissing('cultural_objects', ['slug' => 'long-object']);
        } finally {
            @unlink($uploadedFile->getRealPath());
        }
    }

    /**
     * Test duplicate marker IDs within the sheet roll back the entire import.
     */
    public function test_duplicate_marker_ids_roll_back_import(): void
    {
        $uploadedFile = $this->makeTempXlsx([
            ['Objek Satu', 'Object One', 'pawongan', 'A', 'A', 'Desc', 'Desc', '', '', 'Y', '', '', 'DUP_MARKER'],
            ['Objek Dua', 'Object Two', 'pawongan', 'B', 'B', 'Desc', 'Desc', '', '', 'Y', '', '', 'DUP_MARKER'],
        ]);

        try {
            $response = $this->actingAs($this->adminUser)
                ->post(route('admin.cultural-objects.import-xlsx'), [
                    'file' => $uploadedFile,
                ]);

            $response->assertRedirect(route('admin.map-manager'));
            $response->assertSessionHas('error');
            $this->assertDatabaseMissing('cultural_objects', ['slug' => 'object-one']);
            $this->assertDatabaseMissing('cultural_objects', ['slug' => 'object-two']);
        } finally {
            @unlink($uploadedFile->getRealPath());
        }
    }

    /**
     * Test invalid extension in assets[] fails validation.
     */
    public function test_invalid_3d_asset_extension_fails_validation(): void
    {
        $uploadedFile = $this->makeTempXlsx([
            ['Objek Satu', 'Object One', 'pawongan', 'A', 'A', 'Desc', 'Desc', '', '', 'Y', '', '', ''],
        ]);
        $badAsset = UploadedFile::fake()->create('script.php', 10);

        try {
            $response = $this->actingAs($this->adminUser)
                ->post(route('admin.cultural-objects.import-xlsx'), [
                    'file' => $uploadedFile,
                    'assets' => [$badAsset],
                ]);

            $response->assertSessionHasErrors(['assets.0']);
        } finally {
            @unlink($uploadedFile->getRealPath());
        }
    }

    /**
     * Test JSON response mode used by the XHR progress bar uploader.
     */
    public function test_import_xlsx_returns_json_when_requested(): void
    {
        Storage::fake('public');

        $uploadedFile = $this->makeTempXlsx([
            ['Objek JSON', 'JSON Object', 'pawongan', 'Singkat', 'Short', 'Desc', 'Desc', '', '', 'Y', '', '', '', 'monumen', '', 'N', 'missing_v1.glb', ''],
        ]);

        try {
            $response = $this->actingAs($this->adminUser)
                ->postJson(route('admin.cultural-objects.import-xlsx'), [
                    'file' => $uploadedFile,
                ]);

            $response->assertOk()
                ->assertJson([
                    'status' => 'success',
                    'imported_count' => 1,
                    'attached_assets' => 0,
                    'missing_assets' => ['missing_v1.glb'],
                ]);
        } finally {
            @unlink($uploadedFile->getRealPath());
        }
    }

    /** @param list<list<string>> $dataRows */
    private function makeTempXlsx(array $dataRows): UploadedFile
    {
        $spreadsheet = new Spreadsheet;
        $sheet = $spreadsheet->getActiveSheet();

        $headers = [
            'Nama (ID)', 'Nama (EN)', 'Kategori', 'Deskripsi Singkat (ID)', 'Deskripsi Singkat (EN)',
            'Deskripsi Lengkap (ID)', 'Deskripsi Lengkap (EN)', 'Latitude', 'Longitude',
            'Akses Disabilitas (Y/N)', 'Catatan Aksesibilitas (ID)', 'Catatan Aksesibilitas (EN)',
            'Marker ID (Opsional)', 'Jenis Tempat (Opsional)', 'Objek Induk (Opsional)',
            'Komponen Detail (Y/N, Opsional)', 'File GLB (Opsional)', 'File USDZ (Opsional)',
            'File Foto (Opsional)',
        ];

        foreach ($headers as $colIndex => $header) {
            $sheet->setCellValue(Coordinate::stringFromColumnIndex($colIndex + 1).'1', $header);
        }
        foreach ($dataRows as $rIdx => $row) {
            foreach ($row as $colIndex => $value) {
                $sheet->setCellValue(Coordinate::stringFromColumnIndex($colIndex + 1).($rIdx + 2), $value);
            }
        }

        $tempFile = tempnam(sys_get_temp_dir(), 'xlsx');
        (new Xlsx($spreadsheet))->save($tempFile);

        return new UploadedFile(
            $tempFile,
            'import_test.xlsx',
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            null,
            true
        );
    }
}
