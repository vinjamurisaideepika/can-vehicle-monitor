#!/usr/bin/env bash
# Runs every check that CI runs, locally. Stops at the first failure.
#   ./check.sh
set -euo pipefail
cd "$(dirname "$0")"

echo ">> shared message database is identical in both firmware trees"
diff firmware/common/can_messages.h firmware/esp32s3_dashboard_node/can_messages.h

echo ">> firmware logic on the host (ASan + UBSan)"
make -C tests --no-print-directory

echo ">> canmon: lint + tests"
(cd host && ruff check . && ruff format --check . && python3 -m pytest -q)

if command -v arm-none-eabi-gcc >/dev/null; then
  echo ">> Engine ECU cross-build"
  make -C tools/ci --no-print-directory deps
  make -C tools/ci --no-print-directory -j"$(getconf _NPROCESSORS_ONLN)"
else
  echo ">> arm-none-eabi-gcc not found, skipping the firmware build"
fi
echo ">> all checks passed"
