__all__ = ["LocalLoop", "create_android_world_agent"]


def __getattr__(name):
    """Lazily expose the public agent API without importing submodules eagerly."""
    if name in __all__:
        from mm_agents.localloop.main import LocalLoop, create_android_world_agent

        exports = {
            "LocalLoop": LocalLoop,
            "create_android_world_agent": create_android_world_agent,
        }
        return exports[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted({*globals(), *__all__})
