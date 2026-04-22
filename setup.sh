#!/bin/bash

set -e

cd "$(dirname "$0")"

python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip

# Common dependencies (all platforms)
python -m pip install pyvisa pyvisa-py numpy

echo "SCPI dependencies installed."

echo ""
echo "Setup complete. Activate your environment with:"
echo "  source venv/bin/activate"
echo "Then run:"
echo "  python run_scope.py"
echo "  python run_compare.py --help"
