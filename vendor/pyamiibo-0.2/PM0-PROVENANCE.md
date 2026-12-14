# PyAmiibo source used by PM0

This directory retains the unmodified PyAmiibo 0.2 program source, setup
metadata, README, and license published by Toby Fleming on PyPI. PM0 retrieved
`pyamiibo-0.2.tar.gz` from
`https://files.pythonhosted.org/packages/98/e1/8c607119025439816e0b778db8132da850ac6470b9dbb6ac9258d397c7d8/pyamiibo-0.2.tar.gz`.
Its SHA-256 is
`63b0c26dd4a6805b3e8655797be93f195d13fe611548eb21111fec4890345542`.
The exact archive is retained at `vendor/pyamiibo-0.2.tar.gz` and copied into
each ARM64 bundle under `third_party/`.

The distribution declares GPLv3 and depends on `cryptography`. Its
`LICENSE.txt`, original headers, and source files are retained. PM0 copies the
five `amiibo/*.py` files and the license into each ARM64 upstream bundle so
`client/pyscripts/amiibo_change_uid.py` can import `amiibo` without installing
from PyPI on the Cardputer. PM0 does not provide Amiibo master keys.
