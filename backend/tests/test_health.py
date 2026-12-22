"""/health shows the settings that matter on the live site."""


def test_health_reports_hours_and_simulator_settings(api):
    r = api.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "enforce_hours": False, "sim_speed": 10.0}
