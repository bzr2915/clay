drc off
foreach cell {SPLIT FRONT} {
gds read [string tolower $cell].gds
load $cell
select top cell
set i 0
foreach pin {inp inn on op net2 VDD VSS} {
 findlabel $pin
 port make [incr i]
}
select top cell
feedback clear
extract all
feedback save $cell.txt
ext2spice lvs
ext2spice
}
quit -noprompt
