from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_astrbot_namespace_package_import_resolves_internal_modules(
    tmp_path: Path,
) -> None:
    script = textwrap.dedent(
        f"""
        import importlib
        import sys
        import types
        from pathlib import Path

        plugin_root = Path({str(ROOT)!r})

        class DummyLogger:
            def __getattr__(self, _name):
                return lambda *_args, **_kwargs: None

        class DummyStar:
            def __init__(self, context):
                self.context = context
                self._context = context

        class DummyStarTools:
            @staticmethod
            def get_data_dir(_plugin_name):
                return str(plugin_root / "data")

        class DummyMessageChain:
            def __init__(self, components=None):
                self.components = components or []

        class DummyComponent:
            def __init__(self, *args, **kwargs):
                self.args = args
                self.kwargs = kwargs

        def decorator(*_args, **_kwargs):
            def apply(target):
                return target
            return apply

        class DummyFilter:
            EventMessageType = types.SimpleNamespace(GROUP_MESSAGE="group")

            def on_platform_loaded(self):
                return decorator()

            def event_message_type(self, *_args, **_kwargs):
                return decorator()

            def command_group(self, *_args, **_kwargs):
                def apply(target):
                    target.command = lambda *_a, **_k: decorator()
                    return target
                return apply

        astrbot = types.ModuleType("astrbot")
        api = types.ModuleType("astrbot.api")
        event = types.ModuleType("astrbot.api.event")
        components = types.ModuleType("astrbot.api.message_components")
        star = types.ModuleType("astrbot.api.star")
        web = types.ModuleType("astrbot.api.web")

        api.AstrBotConfig = dict
        api.logger = DummyLogger()
        event.AstrMessageEvent = object
        event.MessageChain = DummyMessageChain
        event.filter = DummyFilter()
        components.At = DummyComponent
        components.Plain = DummyComponent
        star.Context = object
        star.Star = DummyStar
        star.StarTools = DummyStarTools
        star.register = decorator
        web.json_response = lambda data=None, **kwargs: (data, kwargs)
        web.request = types.SimpleNamespace(username="", query={{}})

        sys.modules.update(
            {{
                "astrbot": astrbot,
                "astrbot.api": api,
                "astrbot.api.event": event,
                "astrbot.api.message_components": components,
                "astrbot.api.star": star,
                "astrbot.api.web": web,
            }}
        )

        data_package = types.ModuleType("data")
        data_package.__path__ = []
        plugins_package = types.ModuleType("data.plugins")
        plugins_package.__path__ = []
        plugin_package = types.ModuleType(
            "data.plugins.astrbot_plugin_newapi_welcome_gift"
        )
        plugin_package.__path__ = [str(plugin_root)]
        sys.modules["data"] = data_package
        sys.modules["data.plugins"] = plugins_package
        sys.modules[
            "data.plugins.astrbot_plugin_newapi_welcome_gift"
        ] = plugin_package

        module = importlib.import_module(
            "data.plugins.astrbot_plugin_newapi_welcome_gift.main"
        )
        assert module.PLUGIN_NAME == "astrbot_plugin_newapi_welcome_gift"
        assert module.PLUGIN_VERSION == "1.2.0"
        """
    )
    environment = dict(os.environ)
    environment.pop("PYTHONPATH", None)

    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr
