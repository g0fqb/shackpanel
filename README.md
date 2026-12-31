# ShackPanel

Remote control for Icom radios, with a panel in your web browser that looks like the front of a radio.
Tuning, waterfall, sound, memory banks and the everyday receive controls, on a PC, Mac, tablet or phone.

![The panel, showing the built-in pretend radio](docs/panel.png)

**This version is receive only.** There is no transmit command in the program.

| Radio | By USB | By its network socket |
|---|---|---|
| IC-7610 | Working | Working, newly added |
| IC-9700 | Working (waterfall not yet tried) | New, please try it |
| IC-7300MK2 | Please try it | Please try it |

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

## Using WSJT-X, JTDX or a logger at the same time (Windows)

Several programs can share the radio through virtual COM ports.

1. You need pairs of virtual COM ports, made by the free com0com program. [ShackPorts](https://github.com/g0fqb/ShackPorts) can set them up.
2. On the **Radios** page press **Edit** on your radio, and tick one port for each program, such as COM14.
3. In the other program choose your radio's model and that port. The speed does not matter.

ShackPanel must be running. Anything that would transmit is refused in this version.

**Sound.** A radio on a USB lead has its own sound device, so choose that in the other program as usual.
For a radio on the network, ShackPanel can play its sound into a virtual audio cable:

1. Install the free [VB-CABLE](https://vb-audio.com/Cable/) (Windows) or [BlackHole](https://existential.audio/blackhole/) (Mac).
2. On the **Radios** page press **Edit** on the radio, choose the cable, and press **Save**.
3. In WSJT-X or JTDX choose the sound input named under the box, such as *CABLE Output*.

On a two-receiver radio this is MAIN. On a Mac there are no virtual COM ports yet, so keep the panel open and set the
frequency by hand in the other program.

## Sharing a radio with club members

Run ShackPanel on one computer that stays on, and let members open it in their own browsers. They install nothing.

1. Double-click **ShackPanel password**, choose the shack password, and start ShackPanel again.
2. Log in, press **RADIOS**, then **MEMBERS**, then **Add a member**: callsign, licence class, and what they may do.
3. Pass on the temporary password it shows. They choose their own when they first log in.

Members log in with their callsign. Any number can watch and listen, but only one at a time has control, by pressing
**TAKE CONTROL**. Someone else can take over after 15 minutes without use, or a minute after they leave. An
administrator can take over at any time. The Members page also shows who did what.

Each member's licence class and bands set where they will be able to transmit, using Ofcom's published tables. Nothing
transmits yet, so for now the panel just shows the limit. Under a club licence Ofcom lets only Full licence holders
operate unsupervised, and that is the starting setting.

Members, their scrambled passwords and the activity log are kept in the ShackPanel folder on that computer. No outside service is used.
The link is not encrypted, so do not open it to the internet without a VPN or HTTPS in front.

## Trying it out for us

This is an early version and reports are welcome, good or bad. Please say which radio, Mac or Windows, network or USB,
and what any message on the screen said. Use the [Issues](https://github.com/g0fqb/shackpanel/issues) page, or just tell us.

- It cannot transmit, but it **does** retune the radio and change its receive settings. If the radio is shared, check
  nobody is using it first.
- A radio may accept only one network connection at a time, so close ShackPanel when you have finished.

**Not there yet**

- Transmit.
- Data programs such as WSJT-X can follow the radio (below), but cannot transmit.
- MAIN and SUB as two full receivers, and a Raspberry Pi version.

## For developers

With Python 3.11 or newer, from a clone of this repository:

    python -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt     (Windows: .venv\Scripts\python)
    .venv/bin/python -m shackpanel --demo                   a pretend radio, no hardware needed
    .venv/bin/python -m unittest tests.test_panel

MIT licence. The network link builds on packet layouts documented by icom-lan: see [THIRD_PARTY.md](THIRD_PARTY.md).
