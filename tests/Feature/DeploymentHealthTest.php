<?php

namespace Tests\Feature;

use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Redis;
use RuntimeException;
use Tests\TestCase;

class DeploymentHealthTest extends TestCase
{
    public function test_checks_are_disabled_outside_deployment(): void
    {
        config(['deployment.health_checks' => false]);
        DB::shouldReceive('connection')->never();
        Redis::shouldReceive('connection')->never();

        $this->getJson('/up')->assertOk()->assertJson(['status' => 'up']);
    }

    public function test_a_ready_application_checks_database_and_redis(): void
    {
        config(['deployment.health_checks' => true]);
        DB::shouldReceive('connection->select')->once()->with('SELECT 1')->andReturn([]);
        Redis::shouldReceive('connection->ping')->once()->andReturn(true);

        $this->getJson('/up')->assertOk()->assertJson(['status' => 'up']);
    }

    public function test_a_database_failure_prevents_readiness_without_exposing_credentials(): void
    {
        config(['deployment.health_checks' => true, 'app.debug' => false]);
        DB::shouldReceive('connection->select')->once()->andThrow(new RuntimeException('secret-password'));
        Redis::shouldReceive('connection')->never();

        $this->getJson('/up')->assertStatus(500)->assertExactJson(['status' => 'down'])->assertDontSee('secret-password');
    }

    public function test_a_redis_failure_prevents_readiness(): void
    {
        config(['deployment.health_checks' => true, 'app.debug' => false]);
        DB::shouldReceive('connection->select')->once()->andReturn([]);
        Redis::shouldReceive('connection->ping')->once()->andThrow(new RuntimeException('Redis unavailable'));

        $this->getJson('/up')->assertStatus(500)->assertExactJson(['status' => 'down']);
    }
}
