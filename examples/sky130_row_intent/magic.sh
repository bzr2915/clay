set -eu
export PDK_ROOT=$(mktemp -d)
trap 'unlink "$PDK_ROOT/sky130A"; rmdir "$PDK_ROOT"' EXIT
ln -s "${SKY130A:?set SKY130A to the absolute PDK directory}" "$PDK_ROOT/sky130A"
for name in "$@"; do
magic -dnull -noconsole -rcfile "$PDK_ROOT/sky130A/libs.tech/magic/sky130A.magicrc" < "$name.tcl" > "$name.log" 2>&1
done