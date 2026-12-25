set -eu
export PDK_ROOT=$(mktemp -d)
trap 'unlink "$PDK_ROOT/sky130A"; rmdir "$PDK_ROOT"' EXIT
ln -s "${SKY130A:?set SKY130A to the absolute PDK directory}" "$PDK_ROOT/sky130A"
n=${NETGEN_TCL:?set NETGEN_TCL to the Netgen Tcl directory}
sed "s|/usr/lib/netgen/tcl|$n|g" "$n/netgen.tcl" > local.tcl
for dir in "$@"; do
 (
 cd "$dir"
 magic -dnull -noconsole -rcfile "$PDK_ROOT/sky130A/libs.tech/magic/sky130A.magicrc" < ../../verify.tcl > magic.log 2>&1
 tclsh ../local.tcl -batch lvs "layout.spice primitive" "row.spice ROW" "$PDK_ROOT/sky130A/libs.tech/netgen/sky130A_setup.tcl" row.lvs > netgen.log 2>&1
 )
done
