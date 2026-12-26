# Tk acceptance driver for our own packaged application. Loaded only in the
# private test process. Inputs and output folders are supplied by the runner.
namespace eval qa {
    variable root $::env(OT_CANDIDATE_CASE)
    variable src [file join $root inputs]
    variable report [open [file join $root controls.log] {WRONLY CREAT EXCL}]
    fconfigure $report -encoding utf-8 -buffering line
    variable dialogError ""
}

proc qa::log {message} {puts $::qa::report $message}
proc qa::eq {result expected} {
    if {$result ne $expected} {error "expected <$expected>, got <$result>"}
}
proc qa::walk {parent} {
    set result {}
    foreach child [winfo children $parent] {
        if {[winfo class $child] ne "Toplevel"} {
            lappend result $child {*}[walk $child]
        }
    }
    return $result
}
proc qa::find {parent kind {caption *}} {
    set result {}
    foreach w [walk $parent] {
        if {[winfo class $w] ne $kind} continue
        if {$caption eq "*" || [string match $caption [$w cget -text]]} {lappend result $w}
    }
    return $result
}
proc qa::one {widgets} {
    if {[llength $widgets] != 1} {error "expected one widget, found <$widgets>"}
    return [lindex $widgets 0]
}
proc qa::press {parent text} {
    log "invoke $text"
    set w [one [find $parent TButton $text]]
    if {[$w instate disabled]} {error "disabled button: $text"}
    $w invoke
    update idletasks
}
proc qa::field {label} {
    variable main
    set w [one [find $main Label $label]]
    set row [winfo children [winfo parent $w]]
    set control [lindex $row [expr {1+[lsearch -exact $row $w]}]]
    if {[winfo class $control] eq "Frame"} {return [one [find $control Entry]]}
    return $control
}
proc qa::input {widget value} {
    $widget delete 0 end
    $widget insert 0 $value
    eq [$widget get] $value
}
proc qa::select {widget value} {
    set i [lsearch -exact [$widget cget -values] $value]
    if {$i < 0} {error "missing choice $value"}
    $widget current $i
    event generate $widget <<ComboboxSelected>>
    eq [$widget get] $value
}
proc qa::until {test} {
    set deadline [expr {[clock milliseconds]+20000}]
    while {![uplevel 1 $test]} {
        if {$::qa::dialogError ne ""} {error $::qa::dialogError}
        if {[clock milliseconds] > $deadline} {error "timeout: $test"}
        after 25
        update
    }
}
proc qa::child {title} {
    variable main
    foreach item [winfo children $main] {
        if {[winfo class $item] eq "Toplevel" && [string match $title [wm title $item]]} {
            return $item
        }
    }
    error "missing window: $title"
}
proc qa::run {expected} {
    variable main
    set box [one [find $main Text]]
    press $main 开始
    until {string match "*$expected*" [$box get 1.0 end]}
    log [$box get 1.0 end]
}
proc qa::watermark {} {
    variable main
    variable src
    set preview [field 仅预览匹配报告或*]
    eq [$preview instate selected] 1
    input [field "PDF 文件"] [file join $src marks.pdf]
    set open "查看并勾选 PDF 中的图片"
    set ids [field 水印样本序号*]
    press $main $open
    set picker [child 选择图片水印*]
    set card [one [find $picker TCheckbutton "#4 *"]]
    if {[$card cget -image] eq ""} {error "preview image missing"}
    $card invoke
    press $picker 下一页
    [one [find $picker TCheckbutton "#1 *"]] invoke
    press $picker 取消
    eq [$ids get] 1
    eq [[field 处理方式] get] exact
    eq [[field 样本\ PDF（留空*] get] ""
    $preview invoke
    press $main $open
    set picker [child 选择图片水印*]
    [one [find $picker TCheckbutton "#4 *"]] invoke
    press $picker 下一页
    [one [find $picker TCheckbutton "#1 *"]] invoke
    press $picker 使用所选样本
    eq [$ids get] 1:4,2:1
    eq [[field 处理方式] get] stream-md5
    eq [$preview instate selected] 1
    input [field "样本 PDF 默认页码"] 2.0
    press $main $open
    set picker [child 选择图片水印*]
    eq [[one [find $picker TCheckbutton "#1 *"]] instate selected] 1
    eq [[one [find $picker TEntry]] get] 2
    press $picker 清空选择
    eq [[one [find $picker TButton 使用所选样本]] instate disabled] 1
    press $picker 取消
    eq [$ids get] 1:4,2:1
    [field {使用 PDF 样本时也核对*}] invoke
    run "找到 5 个图片水印"
    set out [file join $::env(APPDATA) OfficerTools output pdf-remove-watermark]
    eq [glob -nocomplain -directory $out *.pdf] {}
    $preview invoke
    input [field "PDF 文件"] [file join $src cancel.pdf]
    press $main 开始
    press $main 取消
    set box [one [find $main Text]]
    until {string match "*任务已取消*" [$box get 1.0 end]}
    log [$box get 1.0 end]
    eq [glob -nocomplain -directory $out cancel*] {}
    input [field "PDF 文件"] [file join $src marks.pdf]
    run "已移除 5 个匹配图片水印"
    eq [llength [glob -directory $out *.txt]] 2
    eq [llength [glob -directory $out *.pdf]] 1
    repair
}
proc qa::repair {} {
    variable main
    variable root
    variable src
    set out [file join $root repair]
    file mkdir $out
    proc ::tk_chooseDirectory {args} {return [file join $::qa::root repair]}
    press $main 输出位置
    input [field "PDF 文件"] [file join $src scan.pdf]
    input [field 页码范围*] 1
    set preview [field 仅预览匹配报告或*]
    set rect [field 扫描修补矩形*]
    set open 在扫描底图上框选修补区
    set apply 使用选区并启用预览
    eq [$preview instate selected] 0
    press $main $open
    set dlg [child 框选修补区*scan.pdf*]
    set canvas [one [find $dlg Canvas]]
    until {expr {[winfo ismapped $canvas]}}
    set button [one [find $dlg TButton $apply]]
    eq [$button instate disabled] 1
    event generate $canvas <ButtonPress-1> -x 0 -y 0
    event generate $canvas <ButtonRelease-1> -x 75 -y 64
    eq [$button instate disabled] 1
    event generate $canvas <ButtonPress-1> -x 56 -y 48
    event generate $canvas <ButtonRelease-1> -x 75 -y 64
    eq [$button instate disabled] 0
    press $dlg 取消
    eq [$rect get] ""
    eq [[field 处理方式] get] stream-md5
    eq [$preview instate selected] 0
    press $main $open
    set dlg [child 框选修补区*scan.pdf*]
    set canvas [one [find $dlg Canvas]]
    until {expr {[winfo ismapped $canvas]}}
    event generate $canvas <ButtonPress-1> -x 75 -y 64
    event generate $canvas <B1-Motion> -x 56 -y 48
    event generate $canvas <ButtonRelease-1> -x 56 -y 48
    press $dlg $apply
    eq [$rect get] "56,48,19,16"
    eq [[field 处理方式] get] scan-repair
    eq [$preview instate selected] 1
    run 仅预览，左侧为原图
    eq [glob -nocomplain -directory $out *.pdf] {}
    eq [llength [glob -directory $out *.png]] 1
    $preview invoke
    run 已另存修补后的
    eq [llength [glob -directory $out *.pdf]] 1
    eq [llength [glob -directory $out *.png]] 1
}
proc qa::chm {} {
    variable src
    input [field "CHM 文件"] [file join $src book.chm]
    eq [[field 网页渲染方式] get] builtin
    foreach label {在正文前插入* 目录中的章节文件缺失*} {
        set w [field $label]
        eq [$w instate selected] 0
        $w invoke
    }
    input [field 目录标题] 验收目录
    run 已保留对应空白页和书签
}
proc qa::dicom {} {
    variable main
    variable src
    input [lindex [find $main Entry] 0] [file join $src rgb.dcm]
    set mode [field 显示兼容方式]
    eq [$mode get] standard
    select $mode original-color
    set scale [field 导出缩放比例*]
    input $scale 125
    run "100% 原尺寸 PNG"
    eq [glob -nocomplain -directory [file join $::env(APPDATA) OfficerTools output dicom-preview] *.png] {}
    input $scale 100
    run 使用原版彩色兼容
}
proc qa::photo {} {
    variable main
    variable src
    input [field 文件夹] [file join $src photos]
    set mode [field 比较方式]
    eq [$mode get] safe
    select $mode original-pixels
    run "相似组 1"
    press $main 并排查看相似图片
    set review [child 重复图片对比]
    until {expr {[llength [find $review TLabel "*96.1%*"]] == 1}}
    log [[one [find $review TLabel "*96.1%*"]] cget -text]
    destroy $review
}
proc qa::psk {} {
    variable main
    variable root
    variable src
    # Only the OS file dialogs are substituted. All app widgets, workers,
    # archive readers and writers run normally in the packaged process.
    proc ::tk_getOpenFile {args} {return $::qa::openPath}
    proc ::tk_chooseDirectory {args} {return $::qa::root}
    proc ::tk_getSaveFile {args} {return [file join $::qa::root exported.psk]}
    set ::qa::openPath [file join $src partial.psk]
    press $main 打开幻灯片工程
    set dlg [child 导入原版*]
    eq [find $dlg TCheckbutton] {}
    press $dlg 取消
    eq [[lindex [find $main Entry] 0] get] ""
    set ::qa::openPath [file join $src sample.psk]
    press $main 打开幻灯片工程
    set dlg [child 导入原版*]
    set steps [one [find $dlg TCheckbutton "*3%*30 ms*精确计时开启*"]]
    eq [$steps instate selected] 1
    set duration [lindex [find $dlg TEntry] 1]
    eq [$duration instate disabled] 1
    $steps invoke
    eq [$duration instate disabled] 0
    $steps invoke
    set i 0
    foreach w [find $dlg TCombobox] {$w current [incr i]}
    eq $i 2
    press $dlg 选择保存位置并导入
    until {expr {![winfo exists $dlg]}}
    eq [file exists [file join $root sample-导入 project.json]] 1
    set queue [[lindex [find $main Entry] 0] get]
    eq [llength [split $queue |]] 2
    press $main 导出原版\ PSK
    set dlg [child 导出原版*]
    press $dlg 取消
    eq [file exists [file join $root exported.psk]] 0
    eq [[lindex [find $main Entry] 0] get] $queue
    press $main 导出原版\ PSK
    set dlg [child 导出原版*]
    set i 0
    foreach w [find $dlg TCombobox] {$w current $i; incr i}
    eq $i 2
    press $dlg "选择位置并导出 PSK"
    until {expr {![winfo exists $dlg]}}
    set ::qa::openPath [file join $root exported.psk]
    eq [file exists $::qa::openPath] 1
    press $main 打开幻灯片工程
    set dlg [child 导入原版*]
    eq [[one [find $dlg TCheckbutton "*3%*30 ms*"]] instate selected] 1
    press $dlg 取消
    # Set the project clock to values that differ from the template.
    # Do not edit the export dialog's defaults: test inheritance and re-import.
    eq [[field 转场计时] get] 按原版百分比步进
    input [field 百分比步长*] 7
    input [field 步进间隔*] 51
    set exact [field 精确计时*]
    eq [$exact instate selected] 1
    $exact invoke
    proc ::tk_getSaveFile {args} {return [file join $::qa::root timed.psk]}
    press $main 导出原版\ PSK
    set dlg [child 导出原版*]
    set timing [winfo parent [one [find $dlg TCheckbutton 精确计时]]]
    set entries [find $timing TEntry]
    eq [llength $entries] 3
    eq [[lindex $entries 1] get] 7
    eq [[lindex $entries 2] get] 51
    eq [[one [find $dlg TCheckbutton 精确计时]] instate selected] 0
    set i 0
    foreach w [find $dlg TCombobox] {$w current $i; incr i}
    eq $i 2
    press $dlg "选择位置并导出 PSK"
    until {expr {![winfo exists $dlg]}}
    set ::qa::openPath [file join $root timed.psk]
    eq [file exists $::qa::openPath] 1
    press $main 打开幻灯片工程
    set dlg [child 导入原版*]
    eq [[one [find $dlg TCheckbutton "*7%*51 ms*精确计时关闭*"]] instate selected] 1
    set i 0
    foreach w [find $dlg TCombobox] {$w current [incr i]}
    eq $i 2
    press $dlg 选择保存位置并导入
    until {expr {![winfo exists $dlg]}}
    eq [file exists [file join $root timed-导入 project.json]] 1
    eq [[field 百分比步长*] get] 7
    eq [[field 步进间隔*] get] 51
    eq [[field 精确计时*] instate selected] 0
    log [[one [find $main Text]] get 1.0 end]
}
proc qa::start {} {
    variable main
    set failed [catch {
        proc ::tk_messageBox {args} {set ::qa::dialogError $args; return cancel}
        set main [one [winfo children .]]
        eq [wm title $main] $::env(OT_CANDIDATE_TITLE)
        until {expr {[winfo ismapped $main]}}
        eq [winfo ismapped $main] 1
        log [list [info nameofexecutable] [wm title $main]]
        switch -exact -- $::env(OT_CANDIDATE_TEST) {
            watermark {watermark}
            chm {chm}
            dicom {dicom}
            photo {photo}
            psk {psk}
            default {error "unknown case"}
        }
        eq $::qa::dialogError ""
    } reason detail]
    if {$failed} {
        log [dict get $detail -errorinfo]
        log $::qa::dialogError
        if {[info exists main]} {foreach box [find $main Text] {log [$box get 1.0 end]}}
        log FAIL
    } else {log PASS}
    close $::qa::report
    destroy .
}
after 500 ::qa::start
