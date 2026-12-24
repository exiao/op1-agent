# Optional factory data

The controller, MIDI tools, USB capture and disk backup work without factory samples. To use factory preset lookup, sequence recovery or local rendering from a factory sample, provide your own unmodified original OP-1 stock image. Use the [manufacturer’s downloads](https://teenage.engineering/downloads/op-1/original). The importer accepts only known #242 and #246 images and reads them locally. It never contacts the instrument or flashes firmware.

The optional importer uses [REA](https://rea.tools/) for SQLite table inspection. The [pinned npm package](../tools/factory/package.json) is independent of the Python environment. Use Node 26.12.1 or later in the 26 series and npm. Installation stays under this checkout. No global agent configuration is required.

```sh
npm ci --prefix tools/factory --omit=optional --ignore-scripts
./tools/factory/node_modules/.bin/rea --version
.venv/bin/python scripts/import_factory.py /absolute/path/to/your/stock.op1
./bin/op1 sounds
```

The importer checks the stock image and the database hashes, requests complete table results and refuses to overwrite an existing bank. The default destination is `research/factory/`. An import of #246 with REA 7.2.0 recovered 193 preset records including 23 sample-based presets. These are factory defaults, independent of the active user slots.

Keep the imported data private. This project contains no stock image, extracted bank, plug-in binaries or factory PCM. See the [REA project](https://github.com/morluto/rea) for the inspection tool.
