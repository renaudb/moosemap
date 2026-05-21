"""Moosemap entry points. PyQGIS must be importable (QGIS install / conda env)."""

from __future__ import annotations

import os
import sys
from enum import StrEnum
from pathlib import Path
from typing import Any

import click
import requests
from osgeo import gdal
from qgis.core import (
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsDataSourceUri,
    QgsLayerTreeGroup,
    QgsProject,
    QgsRasterLayer,
    QgsReferencedRectangle,
    QgsVectorLayer,
)

_qgis_app: Any = None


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
    _qgis_app = QgsApplication([], True)
    _qgis_app.initQgis()

    print(_qgis_app.showSettings())


def get_inventaire_ecoforestier_layer() -> QgsRasterLayer:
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


def get_courbes_niveau_layer() -> QgsRasterLayer:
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


def get_hunting_sectors_layer(reserve: ReserveCode) -> QgsVectorLayer:
    params = {
        "url": f"https://s3.amazonaws.com/imagescloud/documents/tirages/cartes/kml/{reserve}_Secteur_Chasse_Orignal.kmz",
        "layername": "Secteur de chasse à l'orignal",
    }

    url = "/vsicurl/" + "|".join([f"{k}={v}" for k, v in params.items()])

    layer = QgsVectorLayer(url, f"{reserve} Hunting Sectors", "ogr")
    if not layer.isValid():
        raise ValueError(f"Failed to load Hunting Sectors layer: {layer.error().summary()}")

    return layer


def get_sepaq_layer(reserve: ReserveCode, sector: str) -> QgsVectorLayer:
    url = f"https://s3.amazonaws.com/imagescloud/documents/tirages/cartes/{reserve}_Orignal_Secteur_{sector}.pdf"

    pdf_file = Path(f"{reserve}_Orignal_Secteur_{sector}.pdf")
    tif_file = pdf_file.with_suffix(".tiff")

    resp = requests.get(url)
    resp.raise_for_status()

    with open(pdf_file, "wb") as f:
        f.write(resp.content)

    os.environ["GDAL_PDF_DPI"] = "600"
    gdal.Translate(tif_file, pdf_file, format="GTiff")

    layer = QgsRasterLayer(str(tif_file), f"{reserve} Orignal Secteur {sector}", "gdal")
    if not layer.isValid():
        raise ValueError(
            f"Failed to load Orignal Secteur {sector} layer: {layer.error().summary()}"
        )

    return layer


def get_ecoforestier_layer() -> QgsRasterLayer:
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


def build_map(reserve: ReserveCode, sector: str) -> None:
    _init_qgis()

    click.echo(f"Generating project for SEPAQ reserve {reserve}, hunting sector {sector}.")

    project = QgsProject.instance()

    project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))

    click.echo("Adding sepaq layer...")
    sepaq = get_sepaq_layer(reserve, sector)
    project.addMapLayer(sepaq, False)

    click.echo("Adding inventaire ecoforestier layer...")
    inventaire_ecoforestier = get_inventaire_ecoforestier_layer()
    project.addMapLayer(inventaire_ecoforestier, False)

    click.echo("Adding courbes niveau layer...")
    courbes_niveau = get_courbes_niveau_layer()
    project.addMapLayer(courbes_niveau, False)

    click.echo("Adding hunting sectors layer...")
    hunting_sectors = get_hunting_sectors_layer(reserve)
    project.addMapLayer(hunting_sectors, False)

    click.echo("Adding ecoforestier layer...")
    ecoforestier = get_ecoforestier_layer()
    project.addMapLayer(ecoforestier, False)

    click.echo("Add sepaq group...")
    sepaq_group = QgsLayerTreeGroup()
    sepaq_group.setName("sepaq")
    project.layerTreeRoot().addChildNode(sepaq_group)
    sepaq_group.addLayer(sepaq)

    click.echo("Adding imgtopo group...")
    imgtopo_group = QgsLayerTreeGroup()
    imgtopo_group.setName("imgtopo")
    imgtopo_group.addLayer(hunting_sectors)
    imgtopo_group.addLayer(courbes_niveau)
    imgtopo_group.addLayer(inventaire_ecoforestier)
    project.layerTreeRoot().addChildNode(imgtopo_group)

    click.echo("Adding eco group...")
    eco_group = QgsLayerTreeGroup()
    eco_group.setName("eco")
    eco_group.addLayer(hunting_sectors)
    eco_group.addLayer(courbes_niveau)
    eco_group.addLayer(ecoforestier)
    project.layerTreeRoot().addChildNode(eco_group)

    project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(sepaq.extent(), sepaq.crs()))

    project.write(f"moosemap_{reserve}_{sector}.qgs")


@click.command()
@click.argument("reserve", type=click.Choice(ReserveCode))
@click.argument("sector")
def main(reserve: ReserveCode, sector: str) -> None:
    """Create a map for a SEPAQ wildlife reserve hunting sector."""
    build_map(reserve, sector)


if __name__ == "__main__":
    main()
