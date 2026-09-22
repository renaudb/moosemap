"""Moosemap entry points. PyQGIS must be importable (QGIS install / conda env)."""

from __future__ import annotations

import os
import signal
import sqlite3
import sys
import tempfile
from enum import StrEnum
from pathlib import Path
from typing import Any

import click
import requests
from osgeo import gdal
from processing.core.Processing import Processing  # pyright: ignore[reportMissingImports]
from qgis import processing
from qgis.analysis import QgsNativeAlgorithms
from qgis.core import (
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsDataSourceUri,
    QgsLayerTreeGroup,
    QgsProcessingContext,
    QgsProcessingFeedback,
    QgsProject,
    QgsRasterLayer,
    QgsReferencedRectangle,
    QgsVectorLayer,
)

ECO_GROUP = "eco"
IMG_TOPO_GROUP = "imgtopo"
SEPAQ_GROUP = "sepaq"

_qgis_app: Any = None


def _delete_mbtiles_outputs(output_file: Path) -> None:
    for suffix in ("", "-journal", "-wal", "-shm"):
        path = Path(f"{output_file}{suffix}")
        if path.exists():
            click.echo(f"Deleting existing MBTiles file at {path}.")
            path.unlink()


def _tile_mimetype(path: Path) -> str:
    match path.suffix.lower():
        case ".jpg" | ".jpeg":
            return "jpg"
        case ".webp":
            return "webp"
        case _:
            return "png"


def _package_xyz_directory_as_mbtiles(
    tiles_directory: Path,
    output_file: Path,
    name: str,
) -> int:
    tile_files = sorted(
        path for path in tiles_directory.rglob("*") if path.is_file() and path.suffix.lower()
    )
    if not tile_files:
        raise RuntimeError(f"No tile images were generated in {tiles_directory}.")

    first_tile_format = _tile_mimetype(tile_files[0])
    with sqlite3.connect(output_file) as connection:
        connection.executescript(
            """
            CREATE TABLE metadata (name TEXT, value TEXT);
            CREATE TABLE tiles (
                zoom_level INTEGER,
                tile_column INTEGER,
                tile_row INTEGER,
                tile_data BLOB
            );
            CREATE UNIQUE INDEX tile_index
                ON tiles (zoom_level, tile_column, tile_row);
            """
        )
        connection.executemany(
            "INSERT INTO metadata (name, value) VALUES (?, ?)",
            [
                ("name", name),
                ("type", "baselayer"),
                ("version", "1.0"),
                ("description", name),
                ("format", first_tile_format),
            ],
        )

        tile_count = 0
        for path in tile_files:
            relative = path.relative_to(tiles_directory)
            if len(relative.parts) < 3:
                continue

            zoom = int(relative.parts[-3])
            column = int(relative.parts[-2])
            row = int(path.stem)
            tms_row = (2**zoom - 1) - row
            connection.execute(
                """
                INSERT INTO tiles
                    (zoom_level, tile_column, tile_row, tile_data)
                VALUES (?, ?, ?, ?)
                """,
                (zoom, column, tms_row, path.read_bytes()),
            )
            tile_count += 1

    return tile_count


class ReserveCode(StrEnum):
    ASH = "ASH"
    CHC = "CHC"
    LAU = "LAU"
    LVY = "LVY"
    MAS = "MAS"
    MAT = "MAT"
    PAL = "PAL"
    POD = "POD"
    POR = "POR"
    RIM = "RIM"
    ROM = "ROM"
    SPC = "SPC"
    STM = "STM"


class _ClickProcessingFeedback(QgsProcessingFeedback):
    def __init__(self) -> None:
        super().__init__()
        self._last_progress = -1

    def _echo(self, message: str) -> None:
        if message:
            click.echo(message, err=True)

    def setProgress(self, progress: float) -> None:
        super().setProgress(progress)
        rounded_progress = int(progress)
        if rounded_progress != self._last_progress:
            self._last_progress = rounded_progress
            self._echo(f"Processing progress: {rounded_progress}%")

    def pushInfo(self, info: str) -> None:
        self._echo(info)

    def pushCommandInfo(self, info: str) -> None:
        self._echo(info)

    def pushConsoleInfo(self, info: str) -> None:
        self._echo(info)

    def pushDebugInfo(self, info: str) -> None:
        self._echo(info)

    def pushWarning(self, warning: str) -> None:
        self._echo(f"Warning: {warning}")

    def reportError(self, error: str, fatalError: bool = False) -> None:
        prefix = "Fatal error" if fatalError else "Error"
        self._echo(f"{prefix}: {error}")


def _default_qgis_prefix() -> str | None:
    """Best-effort prefix when QGIS_PREFIX_PATH is unset."""
    if sys.platform == "darwin":
        for name in (
            "QGIS-LTR.app",
            "QGIS.app",
            "QGIS Long Term Release.app",
        ):
            p = Path("/Applications") / name
            if p.is_dir():
                return str(p)
    return None


def _init_qgis() -> None:
    """Start the QGIS application context for standalone PyQGIS use (no GUI).

    Call before using ``qgis.core`` providers, layers, or processing.

    Set ``QGIS_PREFIX_PATH`` to the QGIS install prefix (folder that contains the
    usual QGIS ``share`` / plugin layout). On macOS, ``/Applications/QGIS-LTR.app``
    and siblings are probed when the variable is missing.

    Safe to call more than once; subsequent calls are no-ops.
    """
    global _qgis_app

    if QgsApplication.instance() is not None:
        return

    prefix = os.environ.get("QGIS_PREFIX_PATH") or _default_qgis_prefix()
    if not prefix:
        raise RuntimeError(
            "Cannot locate QGIS install. Set environment variable QGIS_PREFIX_PATH "
            "to your QGIS prefix (on macOS, e.g. "
            "/Applications/QGIS-LTR.app/Contents/MacOS)."
        )

    QgsApplication.setPrefixPath(prefix, True)
    _qgis_app = QgsApplication([], False)
    _qgis_app.initQgis()

    print(_qgis_app.showSettings())


def _get_inventaire_ecoforestier_layer() -> QgsRasterLayer:
    uri = QgsDataSourceUri()
    uri.setParam(
        "url",
        "https://servicesmatriciels.mern.gouv.qc.ca/erdas-iws/ogc/wmts/Inventaire_Ecoforestier?SERVICE=WMTS&VERSION=1.0.0&REQUEST=GetCapabilities",
    )
    uri.setParam("layers", "Inventaire_Ecoforestier")
    uri.setParam("styles", "default")
    uri.setParam("format", "image/jpeg")
    uri.setParam("crs", "EPSG:3857")
    uri.setParam("tileMatrixSet", "GoogleMapsCompatibleExt2:epsg:3857")
    uri.setParam("dpiMode", "7")
    uri.setParam("contextualWMSLegend", "0")
    uri.setParam("featureCount", "10")
    uri.setParam("tilePixelRatio", "0")

    url = uri.encodedUri().data().decode("utf-8")

    layer = QgsRasterLayer(url, "Inventaire Ecoforestier", "wms")
    if not layer.isValid():
        raise ValueError(f"Failed to load Inventaire Ecoforestier layer: {layer.error().summary()}")

    return layer


def _get_courbes_niveau_layer() -> QgsRasterLayer:
    uri = QgsDataSourceUri()
    uri.setParam("url", "https://geoegl.msp.gouv.qc.ca/ws/mffpecofor.fcgi?")
    uri.setParam("format", "image/png")
    uri.setParam("transparent", "true")
    uri.setParam("layers", "courbes_niveau_10m")
    uri.setParam("crs", "EPSG:3857")
    uri.setParam("styles", "")

    url = uri.encodedUri().data().decode("utf-8")

    layer = QgsRasterLayer(url, "Courbes Niveau", "wms")
    if not layer.isValid():
        raise ValueError(f"Failed to load Courbes Niveau layer: {layer.error().summary()}")

    return layer


def _get_hunting_sectors_layer(reserve: ReserveCode) -> QgsVectorLayer:
    params = {
        "url": f"https://s3.amazonaws.com/imagescloud/documents/tirages/cartes/kml/{reserve}_Secteur_Chasse_Orignal.kmz",
        "layername": "Secteur de chasse à l'orignal",
    }

    url = "/vsicurl/" + "|".join([f"{k}={v}" for k, v in params.items()])

    layer = QgsVectorLayer(url, f"{reserve} Hunting Sectors", "ogr")
    if not layer.isValid():
        raise ValueError(f"Failed to load Hunting Sectors layer: {layer.error().summary()}")

    return layer


def _get_sepaq_layer(reserve: ReserveCode, sector: str) -> QgsRasterLayer:
    url = f"https://s3.amazonaws.com/imagescloud/documents/tirages/cartes/{reserve}_Orignal_Secteur_{sector}.pdf"

    tif_file = f"{reserve}_Orignal_Secteur_{sector}.tiff"

    resp = requests.get(url)
    resp.raise_for_status()

    f = tempfile.NamedTemporaryFile(suffix=".pdf")
    f.write(resp.content)

    os.environ["GDAL_PDF_DPI"] = "600"
    gdal.Translate(tif_file, f.name, format="GTiff")

    layer = QgsRasterLayer(str(tif_file), f"{reserve} Orignal Secteur {sector}", "gdal")
    if not layer.isValid():
        raise ValueError(
            f"Failed to load Orignal Secteur {sector} layer: {layer.error().summary()}"
        )

    return layer


def _get_ecoforestier_layer() -> QgsRasterLayer:
    uri = QgsDataSourceUri()
    uri.setParam(
        "url",
        "https://geoegl.msp.gouv.qc.ca/ws/mffpecofor.fcgi?",
    )
    uri.setParam("format", "image/png")
    uri.setParam("transparent", "true")
    uri.setParam("layers", "ori_pee_close_scale")
    uri.setParam("styles", "Couleur_avec_etiquette")
    uri.setParam("crs", "EPSG:3857")

    url = uri.encodedUri().data().decode("utf-8")

    layer = QgsRasterLayer(url, "Ecoforestier", "wms")
    if not layer.isValid():
        raise ValueError(f"Failed to load Ecoforestier layer: {layer.error().summary()}")

    return layer


def _create_project(reserve: ReserveCode, sector: str) -> QgsProject:
    click.echo(f"Generating project for SEPAQ reserve {reserve}, hunting sector {sector}.")

    project = QgsProject.instance()
    project.clear()
    project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))

    click.echo("Adding sepaq layer...")
    sepaq = _get_sepaq_layer(reserve, sector)
    project.addMapLayer(sepaq, False)

    click.echo("Adding inventaire ecoforestier layer...")
    inventaire_ecoforestier = _get_inventaire_ecoforestier_layer()
    project.addMapLayer(inventaire_ecoforestier, False)

    click.echo("Adding courbes niveau layer...")
    courbes_niveau = _get_courbes_niveau_layer()
    project.addMapLayer(courbes_niveau, False)

    click.echo("Adding hunting sectors layer...")
    hunting_sectors = _get_hunting_sectors_layer(reserve)
    project.addMapLayer(hunting_sectors, False)

    click.echo("Adding ecoforestier layer...")
    ecoforestier = _get_ecoforestier_layer()
    project.addMapLayer(ecoforestier, False)

    click.echo("Add sepaq group...")
    sepaq_group = QgsLayerTreeGroup()
    sepaq_group.setName(SEPAQ_GROUP)
    project.layerTreeRoot().addChildNode(sepaq_group)
    sepaq_group.addLayer(sepaq)

    click.echo("Adding imgtopo group...")
    imgtopo_group = QgsLayerTreeGroup()
    imgtopo_group.setName(IMG_TOPO_GROUP)
    imgtopo_group.addLayer(hunting_sectors)
    imgtopo_group.addLayer(courbes_niveau)
    imgtopo_group.addLayer(inventaire_ecoforestier)
    project.layerTreeRoot().addChildNode(imgtopo_group)

    click.echo("Adding eco group...")
    eco_group = QgsLayerTreeGroup()
    eco_group.setName(ECO_GROUP)
    eco_group.addLayer(hunting_sectors)
    eco_group.addLayer(courbes_niveau)
    eco_group.addLayer(ecoforestier)
    project.layerTreeRoot().addChildNode(eco_group)

    project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(sepaq.extent(), sepaq.crs()))

    return project


def _build_project(reserve: ReserveCode, sector: str, output_folder: Path) -> None:
    _init_qgis()

    output_folder = output_folder.resolve()
    output_folder.mkdir(parents=True, exist_ok=True)
    os.chdir(output_folder)

    project = _create_project(reserve, sector)

    project.write(str(f"moosemap_{reserve}_{sector}.qgs"))


def _ensure_processing() -> None:
    Processing.initialize()

    registry = QgsApplication.processingRegistry()
    if registry.providerById("native") is None:
        registry.addProvider(QgsNativeAlgorithms())


def _mbtiles_extent(project: QgsProject) -> str:
    extent = project.viewSettings().defaultViewExtent()
    return (
        f"{extent.xMinimum()},{extent.xMaximum()},"
        f"{extent.yMinimum()},{extent.yMaximum()} [{extent.crs().authid()}]"
    )


def _layer_groups(project: QgsProject) -> list[QgsLayerTreeGroup]:
    return [
        child
        for child in project.layerTreeRoot().children()
        if isinstance(child, QgsLayerTreeGroup)
    ]


def _set_only_group_visible(
    groups: list[QgsLayerTreeGroup],
    visible_group: QgsLayerTreeGroup,
) -> None:
    for group in groups:
        group.setItemVisibilityChecked(group is visible_group)


def _run_algorithm(
    algorithm_id: str,
    parameters: dict[str, Any],
) -> None:
    feedback = _ClickProcessingFeedback()
    context = QgsProcessingContext()
    context.setMaximumThreads(1)
    context.setProject(QgsProject.instance())
    previous_sigterm_handler = signal.getsignal(signal.SIGTERM)

    def _cancel_on_sigterm(signum: int, frame: Any) -> None:
        click.echo("Received SIGTERM; canceling processing algorithm...", err=True)
        feedback.cancel()

    signal.signal(signal.SIGTERM, _cancel_on_sigterm)
    try:
        click.echo(f"Running processing algorithm {algorithm_id}...", err=True)
        processing.run(
            algorithm_id,
            parameters,
            feedback=feedback,
            context=context,
        )
        click.echo(f"Finished processing algorithm {algorithm_id}.", err=True)
    finally:
        signal.signal(signal.SIGTERM, previous_sigterm_handler)


def _build_mbtiles(
    reserve: ReserveCode,
    sector: str,
    output_folder: Path,
    min_zoom: int = 8,
    max_zoom: int = 17,
) -> None:
    _init_qgis()
    _ensure_processing()

    output_folder = output_folder.resolve()
    output_folder.mkdir(parents=True, exist_ok=True)
    os.chdir(output_folder)

    project = _create_project(reserve, sector)
    groups = _layer_groups(project)
    original_visibility = [(group, group.itemVisibilityChecked()) for group in groups]
    if not groups:
        raise RuntimeError("No layer groups found to export.")

    parameters: dict[str, Any] = {
        "EXTENT": _mbtiles_extent(project),
        "ZOOM_MIN": min_zoom,
        "ZOOM_MAX": max_zoom,
        "DPI": 96,
        "BACKGROUND_COLOR": "rgba(0, 0, 0, 0)",
        "TILE_FORMAT": 0,
        "QUALITY": 75,
        "METATILESIZE": 4,
        "TILE_WIDTH": 256,
        "TILE_HEIGHT": 256,
        "TMS_CONVENTION": False,
    }

    try:
        for group in groups:
            output_file = Path(f"{group.name()}.mbtiles")
            _delete_mbtiles_outputs(output_file)

            click.echo(f"Generating MBTiles for layer group {group.name()} at {output_file}.")
            _set_only_group_visible(groups, group)

            with tempfile.TemporaryDirectory(dir=output_folder) as tiles_folder_name:
                tiles_folder = Path(tiles_folder_name)
                directory_parameters = {
                    **parameters,
                    "OUTPUT_DIRECTORY": str(tiles_folder),
                    "OUTPUT_HTML": "TEMPORARY_OUTPUT",
                }
                _run_algorithm("native:tilesxyzdirectory", directory_parameters)

                _package_xyz_directory_as_mbtiles(
                    tiles_folder,
                    output_file,
                    group.name(),
                )
    finally:
        for group, is_visible in original_visibility:
            group.setItemVisibilityChecked(is_visible)


@click.group()
def main() -> None:
    """Create maps for a SEPAQ wildlife reserve hunting sector."""


@main.command("project")
@click.argument("reserve", type=click.Choice(ReserveCode))
@click.argument("sector")
@click.option("--output-folder", type=click.Path(path_type=Path), default=Path.cwd())
def project(reserve: ReserveCode, sector: str, output_folder: Path) -> None:
    """Create a QGIS project."""
    _build_project(reserve, sector, output_folder)


@main.command("mbtiles")
@click.argument("reserve", type=click.Choice(ReserveCode))
@click.argument("sector")
@click.option("--output-folder", type=click.Path(path_type=Path), default=Path.cwd())
@click.option("--min-zoom", type=int, default=8, show_default=True)
@click.option("--max-zoom", type=int, default=17, show_default=True)
def mbtiles(
    reserve: ReserveCode,
    sector: str,
    output_folder: Path,
    min_zoom: int,
    max_zoom: int,
) -> None:
    """Create an MBTiles file."""
    _build_mbtiles(reserve, sector, output_folder, min_zoom, max_zoom)


if __name__ == "__main__":
    main()
