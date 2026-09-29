"""Reduce CARR SANS raw detector data to one-dimensional I(q) curves.

The public entry point is the ``sans-reduce`` command line built from
``sans_reduction.cli``; launched without arguments in an interactive
terminal it opens the menu implemented in ``sans_reduction.interactive``.
Importing this namespace stays deliberately cheap: no numerical or file
format dependency is loaded until a subpackage is actually used.

Subpackages carry their own public API:

    calibration      instrument calibration: beam centre, detector
                     distance offset, transmission
    io               parsing and writing: ASCII scans, three-level YAML,
                     .dat curves and HDF5 snapshots
    models           base data models: Scan, IqCurve, workflow config
    reduction        numerical reduction and orchestration: reduce_scan()
    cli              command line interface
    interactive      no-argument console menu
    logging_config   setup_logging(), called once by the program entry

``__version__`` is the package version read from the installation
metadata. It is not a data contract version: SIMPLIFIED_PIPELINE_VERSION,
the HDF5 format version, the YAML schema version and the calibration
report format version are versioned independently of it.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("carr-sans-reduction")
except PackageNotFoundError:
    # Fallback for running from a source tree without `pip install -e .`.
    __version__ = "0.0.0+unknown"

__all__ = [
    "__version__",
]
