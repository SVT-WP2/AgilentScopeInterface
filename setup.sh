#!/bin/bash

set -e

cd "$(dirname "$0")"

python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip

# Common dependencies (all platforms)
python -m pip install pyvisa pyvisa-py numpy

# Windows-only: COM automation for RPI path
if [[ "$OSTYPE" == "msys" || "$OSTYPE" == "win32" || "$OS" == "Windows_NT" ]]; then
    python -m pip install pywin32
    echo "Windows detected — pywin32 installed (RPI path available)"
else
    echo "macOS/Linux detected — pywin32 skipped (SCPI path only)"
fi

echo ""
echo "Setup complete. Activate your environment with:"
echo "  source venv/bin/activate"
echo "Then run:"
echo "  python run_scope.py"
