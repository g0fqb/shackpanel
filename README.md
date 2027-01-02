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

3. Wait for **Done**. It takes a minute or two the first time. New **ShackPanel** icons appear on the Desktop. If the Mac asks whether Terminal may use your Desktop folder, choose **Allow**.
   If you cannot see them, press Cmd and Space together, type `ShackPanel` and press Return.

## Install on Windows

You need nothing beforehand, and there is nothing to download from this page.

1. Open **PowerShell**: press the Windows key, type `powershell`, press Enter.
2. Copy this whole line, paste it into PowerShell and press Enter:

       irm https://raw.githubusercontent.com/g0fqb/shackpanel/main/windows/install.ps1 | iex

3. Wait for **Done**. It takes a minute or two the first time. New **ShackPanel** icons appear on the Desktop.
   If you cannot see them, press the Windows key and type `ShackPanel`.

## Set up your radio

**Through the radio's network socket**

1. On the radio, in its network settings, turn on *Network Control* and set a network user and password.
   Note the radio's IP address, shown in the same menus.
2. Close any other remote program, such as wfview. The radio may only accept one at a time.
3. On the computer, double-click **ShackPanel** on the Desktop. The first time, it opens the **Radios** page.
   Later, press **RADIOS** in the panel to get back to it.
4. Type your callsign at the top and press **Save**. Anyone else who tries the radio while you have it is then told it is in use by you.
5. Press **Add a radio** and fill in the form. **Test** tells you whether it works. Then press **Save**.

You can edit or remove a radio on the same page.

The password is kept in the ShackPanel folder on that computer, unencrypted.

**Through a USB lead**

Add it on the same **Radios** page, choosing *USB lead*. There is no address or password. Close other programs that control the radio first.
For a waterfall, set the radio's *CI-V USB Baud Rate* to Auto.

## Use it

Double-click **ShackPanel** on the Desktop. The panel opens in your browser.
Keep the other window that appears open while you use it; closing that window stops ShackPanel.

**From your phone, tablet or another computer:** open the ShackPanel folder in your home folder, double-click
**SetPassword** (Windows) or **ShackPanel password** (Mac) and choose a password, then start
ShackPanel again. Its window shows the address to type into the other device's browser. The link is not encrypted, so
use it at home or through a VPN, not directly over the internet.

On an iPad or iPhone, press **SOUND OFF** once to turn the sound on. If you hear nothing, check the silent switch.
The computer running ShackPanel must stay on and awake.

**VFOs.** The IC-9700 and IC-7300MK2 have **VFO A**, **VFO B** and **A=B** (copies the one in use to the other). The radio cannot be
asked which is in use, so neither button lights until you first press one. The IC-7610 has MAIN and SUB instead, with **SUB=MAIN**.

**To update,** close ShackPanel and repeat the install steps. Your radios and memories are kept.

**To remove it,** delete the ShackPanel folder in your home folder and the icons on the Desktop, and in the Start menu (Windows) or your own Applications folder (Mac).

## Broadcast stations

Press **SHOW WHAT IS ON NOW**, under the memories, for the broadcast stations scheduled at this moment. Search by name, language or country, and press one to tune to it.
While the list is open, the panel also names the stations listed on the frequency you are tuned to. They are only scheduled: whether you hear one depends on conditions.
The list is the [EiBi schedule](http://www.eibispace.de/) by Eike Bierwirth, fetched from his website at most once a day. ShackPanel shows its broadcasters and time signals.
Tick *Aircraft, ships and military too* for the rest of the list, marked OTHER. In the UK, Ofcom says receivers can typically only be used for general reception, such as broadcast stations and hobby radio:
it can be an offence to listen to messages not meant for you without permission, or to pass on what you heard. Other countries have their own rules. You are responsible for how you use those entries.
A club radio can only tune to them if the club allows *Listen anywhere*, in its website's radio settings.

## Switch the radio on and off

**SWITCH RADIO OFF** puts the radio in standby: its power light blinks orange and its network stays up. **SWITCH RADIO ON** then wakes it.

1. On the radio, in its Network menu, set *Power OFF Setting (for Remote Control)* to **Standby/Shutdown**. ShackPanel
   checks this first, and will not switch off a radio that it could not wake again.
2. If you switch it off at the radio itself, hold POWER and choose **Standby**, not Shutdown.

After a full shutdown, or a power cut, the radio's network is off as well, so nothing can wake it over the network. A USB lead
to a computer at the radio can. This was tried on an IC-7610 and an IC-9700.
A club radio can be switched on by the member using it, but not off.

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

## Using a club's radio

If your club runs a ShackPanel website for its radio, you need only its address and a login. The club gives you both.

1. On the **Radios** page press **Add a radio**, choose *Club radio*, type the website's address and press **Save**.
2. Press **Open** and log in with your callsign. The first time, you choose your own password. That computer then stays logged in for 90 days.
3. Press **Connect**. If someone else has the radio, it says who. Press **Disconnect** when you have finished.

Without a licence you can still join in: the club can give you a listen only account, with a username in place of a callsign.
You can only tune to the bands the club allows. Closing the panel also gives the radio back.

The club website has a **calendar**: log in there to book the radio for half an hour or an hour. When nothing is booked, anyone can use it without booking.
A booking is released if its owner is not on the radio for 10 minutes. ShackPanel tells you when somebody else's booking is coming up.

**For the club:** the website is in the `club` folder. It keeps the members, the radio's own login, the bands and the log,
and lends the radio to one member at a time. ShackPanel then connects straight from the member's computer to the radio, so the
radio's address must be reachable from members' homes. Members are never shown the radio's login, but the app has to
use it, so a determined person could dig it out. Build it with `club/Dockerfile`, set `ADMIN_PASSWORD`, and keep
`/data` on lasting storage. Behind a proxy that sets `X-Real-IP`, such as Railway, also set `BEHIND_PROXY=1`. Always use HTTPS. To show your club's name and badge, put `name.txt` and `logo.png` in `club/brand`.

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
