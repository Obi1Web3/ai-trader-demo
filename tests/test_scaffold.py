"""Basic checks for the Phase 1 package scaffold."""

from trader import __version__


def test_package_has_version() -> None:
    """Expose a package version for installs and diagnostics."""
    assert __version__
