"""新版桌面退出与任务生命周期回归。"""
import threading
from launch_web import _distribution_drop, can_close
from web_bridge import KKToolsBridge


def test_close_waits_for_tasks_without_discarding_edits():
    bridge = KKToolsBridge()
    stop = threading.Event()
    bridge._tasks.start(lambda report: stop.wait(5))
    bridge.set_dirty_state(True)
    confirmations = []
    try:
        assert not can_close(bridge, lambda *args: confirmations.append(args) or True)
        assert not confirmations
        assert bridge.has_unsaved_edits()
    finally:
        stop.set()


def test_close_asks_before_discarding_edits():
    bridge = KKToolsBridge()
    bridge.set_dirty_state(True)
    assert not can_close(bridge, lambda *args: False)
    assert can_close(bridge, lambda *args: True)


def test_close_without_edits_needs_no_prompt():
    assert can_close(KKToolsBridge(), lambda *args: False)


def test_distribution_drop_requires_a_single_matching_native_path(tmp_path):
    file = tmp_path / "演示包 'a'.7z"
    file.touch()
    event = {"dataTransfer": {"files": [{"name": file.name, "pywebviewFullPath": str(file)}]}}
    assert _distribution_drop(event) is None
    event["kkDistributionDropId"] = "demo"
    for path in (file, tmp_path):
        event["dataTransfer"]["files"] = [{"name": path.name, "pywebviewFullPath": str(path)}]
        assert _distribution_drop(event) == {"id": "demo", "path": str(path)}
    for files in ([], [{}, {}], [{"name": file.name}], [{"pywebviewFullPath": str(file), "name": "other"}],
                  [{"name": "relative.zip", "pywebviewFullPath": "relative.zip"}]):
        event["dataTransfer"]["files"] = files
        assert _distribution_drop(event) == {"id": "demo", "path": ""}
