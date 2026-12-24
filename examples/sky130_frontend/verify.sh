set -eu
: "${PDK_ROOT:?Set absolute path containing sky130A}"
setup="$PDK_ROOT/sky130A/libs.tech"
for i in 23 24 25 26; do
 (
 cd "e$i"
 magic -dnull -noconsole -rcfile "$setup/magic/sky130A.magicrc" <verify.tcl > magic.log 2>&1
 if [ "$i" = 26 ]; then
  for case in FRONT SPLIT width; do
   cell=$case
   ref=source
   if [ "$case" = width ]; then cell=FRONT; ref=width; fi
   "${NETGEN:-netgen}" -batch lvs "$cell.spice $cell" "$ref.spice FRONT" "$setup/netgen/sky130A_setup.tcl" "$case.lvs" > "$case.log" 2>&1
  done
 fi
 python3 check.py
 )
done
