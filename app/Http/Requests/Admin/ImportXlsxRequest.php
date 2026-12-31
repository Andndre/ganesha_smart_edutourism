<?php

namespace App\Http\Requests\Admin;

use Illuminate\Foundation\Http\FormRequest;
use Illuminate\Validation\Validator;

class ImportXlsxRequest extends FormRequest
{
    public function authorize(): bool
    {
        return true;
    }

    public function rules(): array
    {
        return [
            'file' => ['required', 'file', 'mimes:xlsx', 'max:10240'],
            'assets' => ['nullable', 'array'],
            'assets.*' => ['file', 'max:51200'],
        ];
    }

    public function after(): array
    {
        return [function (Validator $validator): void {
            foreach ($this->file('assets', []) as $index => $asset) {
                $ext = strtolower($asset->getClientOriginalExtension());
                if (! in_array($ext, ['glb', 'usdz'], true)) {
                    $validator->errors()->add("assets.{$index}", "File '{$asset->getClientOriginalName()}' harus berformat .glb atau .usdz.");
                } elseif ($ext === 'glb' && $asset->getSize() > 10 * 1024 * 1024) {
                    $validator->errors()->add("assets.{$index}", "File GLB '{$asset->getClientOriginalName()}' melebihi batas maksimal 10 MB.");
                } elseif ($ext === 'usdz' && $asset->getSize() > 50 * 1024 * 1024) {
                    $validator->errors()->add("assets.{$index}", "File USDZ '{$asset->getClientOriginalName()}' melebihi batas maksimal 50 MB.");
                }
            }
        }];
    }
}
