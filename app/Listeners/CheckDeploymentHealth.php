<?php

namespace App\Listeners;

use Illuminate\Foundation\Events\DiagnosingHealth;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Redis;
use RuntimeException;
use Throwable;

class CheckDeploymentHealth
{
    /**
     * Handle the event.
     */
    public function handle(DiagnosingHealth $event): void
    {
        if (! config('deployment.health_checks')) {
            return;
        }

        try {
            DB::connection()->select('SELECT 1');
            Redis::connection()->ping();
        } catch (Throwable $exception) {
            throw new RuntimeException('Layanan pendukung belum siap.', previous: $exception);
        }
    }
}
