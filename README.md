# ShackPanel

Remote control for Icom radios, with a panel in your web browser that looks like the front of a radio.
Tuning, waterfall, sound, memory banks and the everyday receive controls, on a PC, Mac, tablet or phone.

![The panel, showing the built-in pretend radio](docs/panel.png)

**This version is receive only.** There is no transmit command in the program.

| Radio | By USB | By its network socket |
|---|---|---|
| IC-7610 | Working | New, tested so far only against a pretend radio |
| IC-9700 | Working (waterfall not yet tried) | New, tested so far only against a pretend radio |
| IC-7300MK2 | Not yet tried on a real one | Not yet tried on a real one |

## Install on a Mac

You need nothing beforehand, and there is nothing to download from this page.

1. Open **Terminal**: press Cmd and Space together, type `terminal`, press Return.
2. Copy this whole line, paste it into Terminal and press Return:

       curl -L https://github.com/g0fqb/shackpanel/archive/refs/heads/main.tar.gz | tar xz -C /tmp && bash /tmp/shackpanel-main/mac/install.sh

3. Wait for **Done**. It takes a minute or two the first time. New **ShackPanel** icons appear on the Desktop.

## Install on Windows

You need nothing beforehand, and there is nothing to download from this page.

1. Open **PowerShell**: press the Windows key, type `powershell`, press Enter.
2. Copy this whole line, paste it into PowerShell and press Enter:

       irm https://raw.githubusercontent.com/g0fqb/shackpanel/main/windows/install.ps1 | iex

3. Wait for **Done**. It takes a minute or two the first time. New **ShackPanel** icons appear on the Desktop.

## Set up your radio

**Through the radio's network socket**

1. On the radio, in its network settings, turn on *Network Control* and set a network user and password.
   Note the radio's IP address, shown in the same menus.
2. Close any other remote program, such as wfview. The radio may only accept one at a time.
3. On the computer, double-click **ShackPanel** on the Desktop. The first time, it opens the **Radios** page.
   Later, press **RADIOS** in the panel to get back to it.
4. Press **Add a radio** and fill in the form. **Test** tells you whether it works. Then press **Save**.

You can edit or remove a radio on the same page.

The password is kept in the ShackPanel folder on that computer, unencrypted.

**Through a USB lead**

Add it on the same **Radios** page, choosing *USB lead*. There is no address or password. Close other programs that control the radio first.
For a waterfall, set the radio's *CI-V USB Baud Rate* to Auto.

## Use it

Double-click **ShackPanel** on the Desktop. The panel opens in your browser.
Keep the other window that appears open while you use it; closing that window stops ShackPanel.

**From your phone, tablet or another computer:** double-click **ShackPanel password** and choose a password, then start
ShackPanel again. Its window shows the address to type into the other device's browser. The link is not encrypted, so
use it at home or through a VPN, not directly over the internet.

**To update,** close ShackPanel and repeat the install steps. Your radios and memories are kept.

**To remove it,** delete the ShackPanel folder in your home folder and the icons on the Desktop.

## Planned

Setup page with named users, proper MAIN and SUB, Raspberry Pi version, transmit, and sharing COM ports and sound with other PCs.

## For developers

With Python 3.11 or newer, from a clone of this repository:

    python -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt     (Windows: .venv\Scripts\python)
    .venv/bin/python -m shackpanel --demo                   a pretend radio, no hardware needed
    .venv/bin/python -m unittest tests.test_panel

MIT licence. The network link builds on packet layouts documented by icom-lan: see [THIRD_PARTY.md](THIRD_PARTY.md).
