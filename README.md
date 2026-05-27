MooseMap
========
A simple script to generate a GQIS project with SEPAQ moose hunting maps.

Usage
-----
Create a QGIS project:

    ./moosemap project <reserve> <sector> --output-folder=<output>

Create an MBTiles file:

    ./moosemap mbtiles <reserve> <sector> --output-folder=<output>

Open project:

    open <output>/moosemap_<reserve>_<sector>.qgs
