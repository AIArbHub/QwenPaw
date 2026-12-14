# -*- coding: utf-8 -*-
import logging
import os
import sys
import time

# ---- qwenpaw → aiarb compatibility shim ---------------------------------
# Some legacy code and installed plugins may still import ``qwenpaw.xxx``.
# A bare ``sys.modules["qwenpaw"] = aiarb`` alias is NOT enough: importing
# ``qwenpaw.providers.model_info`` would re-execute the file under a second
# module name, producing a duplicate ``ModelInfo`` class that fails pydantic
# identity checks.  Instead we install a meta-path finder that resolves every
# ``qwenpaw.*`` request to the *same* module object as ``aiarb.*`` without
# re-running any code.
import importlib.abc
import importlib.machinery


class _QwenpawAliasLoader(importlib.abc.Loader):
    """Loader that binds a ``qwenpaw.X`` spec to the real ``aiarb.X`` module."""

    def __init__(self, alias_name: str, real_name: str) -> None:
        self._alias_name = alias_name
        self._real_name = real_name

    def create_module(self, spec):  # noqa: D102 - default module creation
        return None

    def exec_module(self, module) -> None:  # noqa: D102
        real = importlib.import_module(self._real_name)
        # CPython rebinds sys.modules[spec.name] after exec_module; pointing
        # it at the real module makes ``qwenpaw.X`` identical to ``aiarb.X``.
        sys.modules[self._alias_name] = real


class _QwenpawAliasFinder(importlib.abc.MetaPathFinder):
    """Resolve ``qwenpaw[.x]`` imports to the real ``aiarb`` module objects."""

    def find_spec(self, fullname, path=None, target=None):  # noqa: D102
        if fullname != "qwenpaw" and not fullname.startswith("qwenpaw."):
            return None
        real_name = "aiarb" + fullname[len("qwenpaw"):]
        try:
            importlib.import_module(real_name)
        except ImportError:
            return None
        loader = _QwenpawAliasLoader(fullname, real_name)
        return importlib.machinery.ModuleSpec(fullname, loader)


# Top-level alias for code doing ``import qwenpaw`` / ``from qwenpaw import x``.
sys.modules.setdefault("qwenpaw", sys.modules[__name__])
# Sub-module alias resolution without re-executing any module body.
sys.meta_path.insert(0, _QwenpawAliasFinder())
# ---- end compatibility shim --------------------------------------------

# Acquire environment custody before compatibility shims or third-party imports.
# The lazy plugins package and this module are stdlib-only and PYZ compatible.
from .plugins import dependency_maintenance as _environment_custody

from .plugins.dependency_recovery import (
    recover_additions as _recover_additions,
)

_environment_custody.state_root()
_recover_additions(_environment_custody.host_sites())
_environment_custody.lease_environment(_environment_custody.host_sites())

# These imports must follow environment custody acquisition.
from . import _compat as _compat_bootstrap  # noqa: E402
from .utils.logging import setup_logger  # noqa: E402

# Fallback before we can safely read canonical constant definitions.
LOG_LEVEL_ENV = "AIARB_LOG_LEVEL"

_bootstrap_err: Exception | None = None
try:
    # Load persisted env vars before importing modules that read env-backed
    # constants at import time (e.g., WORKING_DIR).
    from .envs import load_envs_into_environ

    load_envs_into_environ()
except Exception as exc:
    # Best effort: package import should not fail if env bootstrap fails.
    _bootstrap_err = exc

_t0 = time.perf_counter()
setup_logger(os.environ.get(LOG_LEVEL_ENV, "info"))

if _bootstrap_err is not None:
    logging.getLogger(__name__).warning(
        "aiarb: failed to load persisted envs on init: %s",
        _bootstrap_err,
    )
logging.getLogger(__name__).debug(
    "%.3fs package init",
    time.perf_counter() - _t0,
)
