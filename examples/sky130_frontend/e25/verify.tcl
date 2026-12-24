drc off
gds read controls.gds
load BASE
select top cell
drc style drc(full)
drc euclidean on
drc on
drc check
drc catchup
puts "BASELINE [drc list count total]"
drc off
load BROKEN
select top cell
extract all
ext2spice lvs
ext2spice
feedback clear
drc off
gds read front.gds
load FRONT
select top cell
box values 0 0 0 0
select top cell
drc style drc(full)
drc euclidean on
drc on
drc check
drc catchup
puts "COUNT [drc list count total]"
puts "RULES [drc list why]"
extract all
feedback save feedback.txt
ext2spice lvs
ext2spice
quit -noprompt
