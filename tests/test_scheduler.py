from info_collector.config import AppConfig, ScheduleConfig, Settings
from info_collector.scheduler import create_scheduler


def test_daily_schedule_uses_schedule_timezone():
    settings = Settings(
        app=AppConfig(timezone="Asia/Bangkok"),
        schedule=ScheduleConfig(enabled=True, daily_time="21:00", timezone="Asia/Shanghai"),
    )

    scheduler = create_scheduler(settings)
    assert scheduler is not None
    job = scheduler.get_job("daily-briefing")

    assert job is not None
    assert str(job.trigger.timezone) == "Asia/Shanghai"
