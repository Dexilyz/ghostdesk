# Test window for WinBG self-checks (standard Win32 controls). State is mirrored into the title.
# It never activates itself: shown without activation, so it can't pull the user out of a game.
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -ReferencedAssemblies System.Windows.Forms, System.Drawing -TypeDefinition @'
public class QuietForm : System.Windows.Forms.Form {
    protected override bool ShowWithoutActivation { get { return true; } }
    protected override System.Windows.Forms.CreateParams CreateParams {
        get { var cp = base.CreateParams; cp.ExStyle |= 0x08000000; return cp; } // WS_EX_NOACTIVATE
    }
}
'@
$f = New-Object QuietForm
$f.Text = 'WinBG test app'
$f.Size = New-Object Drawing.Size(420, 240)
$f.StartPosition = 'Manual'
$f.Location = New-Object Drawing.Point(200, 200)
$script:n = 0
$lbl = New-Object Windows.Forms.Label; $lbl.Text = '0 clicks'; $lbl.Location = '20,15'; $lbl.AutoSize = $true
$btn = New-Object Windows.Forms.Button; $btn.Text = 'Press me'; $btn.Location = '20,45'; $btn.Width = 120
$box = New-Object Windows.Forms.TextBox; $box.Location = '20,85'; $box.Width = 360
$chk = New-Object Windows.Forms.CheckBox; $chk.Text = 'Option'; $chk.Location = '20,120'
$upd = { $f.Text = "WinBG test app [$script:n clicks] [$($box.Text)] [check=$($chk.Checked)]" }
$btn.Add_Click({ $script:n++; $lbl.Text = "$script:n clicks"; & $upd })
$box.Add_TextChanged({ & $upd })
$chk.Add_CheckedChanged({ & $upd })
$f.Controls.AddRange(@($lbl, $btn, $box, $chk))
[System.Windows.Forms.Application]::Run($f)
