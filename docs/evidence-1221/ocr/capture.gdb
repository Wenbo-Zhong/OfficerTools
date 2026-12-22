set pagination off
set architecture i386
break *0x4eb0c9
break *0x4eb123
run -i"NAME.png" -t"observed.txt" -lLANG -c
set $start=(char*)$eax
find /b1 $start,+65536,0
dump binary memory NAME.utf8 $start $_
continue
set $start=(char*)$eax
find /b1 $start,+65536,0
dump binary memory NAME.hocr $start $_
continue
