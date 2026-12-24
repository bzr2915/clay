drc off
gds read layout.gds
load primitive
select top cell
drc style drc(full)
drc euclidean on
drc on
drc check
drc catchup
puts "COUNT [drc list count total]"
puts [drc listall why]
set i 0
foreach pin {inp inn on op in_stage_net1 VSS} {
 findlabel $pin
 port make [incr i]
}
select top cell
feedback clear
extract all
feedback save warnings.txt
ext2spice lvs
ext2spice -o layout.spice
quit -noprompt
