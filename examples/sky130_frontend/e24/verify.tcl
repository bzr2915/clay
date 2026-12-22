foreach n {old440 new440 old460 new460 old480 new480 zig440 zig460} {
drc off
gds read $n.gds
load $n
select top cell
drc style drc(full)
drc euclidean on
drc on
drc check
drc catchup
puts "TEST $n [drc list count total] [drc list why]"
}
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
