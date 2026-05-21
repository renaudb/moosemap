run: export QGIS_PREFIX_PATH=/Applications/QGIS-LTR.app
run: export PYTHONPATH=$PYTHONPATH:/Applications/QGIS-LTR.app/Contents//Resources/qgis/python/plugins/
run:
	/Applications/QGIS-LTR.app/Contents/MacOS/python main.py $(RESERVE) $(SECTOR)

lint:
	python -m ruff check .

format:
	python -m ruff format .