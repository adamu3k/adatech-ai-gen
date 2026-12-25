# Adatech AI Gen

Write one paragraph. The app writes the script, draws the pictures, turns them into clips with speech and sound, and puts the film together. It runs on your own computer: Windows, Linux, a Mac with an M chip, or a server. Your phone can use it too. It works with NVIDIA, AMD and Intel graphics cards, best with 8 GB or more. It also makes **presentations** that explain themselves. Everything in it is free.

![The dashboard, with two films made by the app](docs/home.png)

![The script, split into scenes and shots](docs/shots.png)

## Install

Get the file for your computer from [Releases](https://github.com/adamu3k/adatech-ai-gen/releases/latest).

| Computer | File | Tested by the author |
| --- | --- | --- |
| Windows 10 and 11 | `windows-setup.exe`, or `windows-portable.zip` | Yes |
| Linux, 64-bit Intel or AMD | `linux.tar.gz` | Yes, on Ubuntu 24.04, without a graphics card |
| Server without a screen | `linux.tar.gz` | Yes, on Ubuntu 24.04, without a graphics card |
| Mac with an M chip | `mac.zip` | **No.** There was no Mac to try it on |
| Android phone or tablet | `android.apk` | Yes, on an Android 14 emulator |
| iPhone and iPad | Nothing to install, see below | No |

### Windows

1. Run the setup file.
2. Leave "Install the AI engines" ticked. For the video engine, read the two licences and tick the box.
3. Open the app. It downloads everything else and shows the progress in **Setup**. You can close it during a download; it carries on next time.

Nothing else needs to be installed. FreeVideo, ComfyUI and Ollama run in the background without windows of their own, and stop when you close the app. Windows may say the installer comes from an unknown publisher, because it isn't signed: choose **More info**, then **Run anyway**.

### Linux

```sh
tar -xzf Adatech-AI-Gen-*-linux.tar.gz
cd Adatech-AI-Gen && ./start.sh
```

The first start fetches Python and the other parts into `~/.local/share/adatech-ai-gen`; nothing on the system changes. The app opens in your web browser. The Vulkan engine needs your card's normal driver and the packages `libvulkan1` and `libgomp1`. On an AMD BC-250 use Linux: it has no Windows graphics driver.

### Server

```sh
./start.sh --server
```

It prints an address and a key. Open the address on any computer or phone and type the key. To keep it running, edit and install `adatech-ai-gen.service`; the steps are inside. Only your own network can reach it. For access from outside, use a private network such as Tailscale. `--allow-internet` opens it to everyone, so use that only behind HTTPS.

### Mac

Unzip the file and move the app to Applications. It has no Apple signature, so the first time macOS refuses: open **System Settings**, **Privacy & Security**, and choose **Open Anyway**. The first start takes a few minutes. Making pictures and clips needs macOS 26 or newer.

### Phone

1. On the computer, press **Phone** on the left and turn on phone access. On Windows, also press **Let phones through** and choose Yes, or Windows blocks the phone.
2. Connect the phone to the same Wi-Fi and scan the code with its camera. The app opens, already signed in.
3. To keep it as an app: on Android, install the APK, press **Find my computer** and type the key. On an iPhone, choose **Share** and **Add to Home Screen**.

The phone shows the same app: write stories, check pictures, follow the time left, watch and save films. The computer does the work and must stay on.

![The app on a phone](docs/phone.png)

### Updates

Press **Check for updates** at the bottom left, or in Settings. If there is a new version, **Update** fetches it from this page's releases, checks its SHA-256, installs it and opens the app again. Movies, settings and engines stay. The app asks GitHub once a day whether there is a new version; you can turn that off in Settings. Two copies can't update themselves: the portable Windows zip, and one that runs from source code. The update button came with 1.3.0, so from an older version you install 1.3.0 once by hand.

## The engines

### Models

![The Models page](docs/models.png)

**Models** lists every AI the app can use, by job: writing, drawing, clips and voices. Press **Install the best for me** and the computer picks what suits your card, or install and choose each one yourself. **By hand** shows the files, their addresses and the folder, for slow internet or a computer without it.

Two picture models are extra downloads for the Vulkan engine:

| Model | Download | Good at |
| --- | --- | --- |
| FLUX.2 Klein, finer (Q8) | 4 GB | The same faces, with less detail lost |
| Z-Image Turbo | 4 GB | Lifelike single pictures, for presentations |

Both need a card with 6 GB or more. On the 4 GB test card one Z-Image picture took 6 minutes, against 3 for the normal Klein. The finer Klein hasn't been tested on any card yet.

If the usual disk is too small, the app takes the one with the most room. Built-in disks come before USB disks. A USB disk must stay plugged in.

A disk formatted as FAT32 can't hold files over 4 GB. The Vulkan engine fits on one; the other engines and the finer Klein don't, and the app says so before it downloads anything. Use a disk formatted as NTFS or exFAT.

### Parts

![Setup with an AMD RX 5700](docs/setup.png)

| Part | What it does | Download | Disk space |
| --- | --- | --- | --- |
| AI Director (Ollama, Qwen) | Script, scenes and prompts | 8 GB | 13 GB |
| Kokoro voices | Narrator and spare voices | 0.1 GB | 1 GB |
| Video engine (FreeVideo, MiniMax H3, Qwen-Image) | Clips with speech, and pictures | 64 GB | 74 GB |
| ComfyUI with FLUX.2 Klein | A second picture engine, and your own workflows | 15 GB | 22 GB |
| Fast clips (LTX-2.5) | Faster clips with speech. Needs a free Hugging Face key | 40 GB | 38 GB |
| Light video engine (FastH3 Trim) | Clips with speech on AMD, Tesla and older cards | 38 GB | 36 GB |
| Vulkan engine (FLUX.2 Klein, FastWan 2.2) | Pictures and clips on cards the others leave out, and on Macs. No speech in the clips; Kokoro speaks, so lips don't match | 13 GB | 14 GB |

Setup ticks what suits your card. You don't need all of it.

The video engine is only for Windows. On Linux, ComfyUI, Fast clips and the Light video engine need an NVIDIA card.

### What the computer needs

- 16 GB of memory (32 GB is clearly faster) and an SSD with 70 to 110 GB free.
- For AI video, a graphics card. **Setup** has a button that tests yours:

| Card | Clip engines | How sure |
| --- | --- | --- |
| NVIDIA RTX 30-series and newer, A2, L4, RTX A2000 12 GB, RTX 4000 SFF Ada | All | Others report these engines working on RTX cards |
| Tesla T4 | Fast clips, Light video engine | Should work; no published times found |
| GTX 10-series 8 GB, Tesla P4, P40, P100, V100 | Fast clips, Light video engine | Uses ComfyUI's build for older cards; slow, no published times found |
| AMD RX 9000, 7000, 6000 | Fast clips, Light video engine | Others report both model families on the RX 9060 XT. RX 6000 is less certain. Needs Windows 11 |
| Intel Arc | Fast clips, Light video engine | Least tested |
| AMD RX 5700, RX 580 8 GB, Vega, PRO W5700, Tesla M40 and M60 | Vulkan engine | Others report its picture part working on an RX 5700. Clips there are untested |
| AMD BC-250 (Linux) | Vulkan engine | Others report FLUX.2 Klein and Wan working on it |
| Cards with 4 to 6 GB | Vulkan engine | **Tested here** on a GTX 1050 Ti with 4 GB: a picture in about 80 to 120 seconds, a 2-second clip at 640×384 in 99 seconds |

The author has run AI video only on that GTX 1050 Ti. If the app misjudges a card, choose how to use it under **Is your card treated wrongly?** in Setup. Server cards have no fan and no screen output: put a fan on them, keep another card or built-in graphics for the screen, and turn on Above 4G Decoding in the BIOS. With two cards, choose one in Setup.
- Without a suitable card you can still write scripts, bring pictures from Gemini and make films from moving pictures.

## The workflow

![The workflow page](docs/workflow.png)

**Workflow** shows every step as a box: who does it, whether it works, and how far your movie is. Choose another engine for a step there. **Connect everything** puts wrong choices right and installs what is missing; **Check the connections** tries each one.

You can bring your own ComfyUI workflows. In ComfyUI choose **Workflow**, **Export (API)**, and add the file. The app finds the places for the prompt, picture, size and seed and connects them. You can also save the built-in workflows as files.

## Stories

- **Write mine:** type a title or a rough idea, choose the feeling and the ending, and the AI writes the whole story.
- **Ready stories:** six samples, and a button that brings in more from African Storybook. Those may be adapted, also for money, if you name the writer; the app shows who that is.
- **Example films:** short films made with this app. Open one to see its script, pictures and clips.
- **New ideas, Old tales, Wikipedia:** five invented stories, or a search. Only the words you type are sent to the site you search.

![Ready stories](docs/stories.png)

A Word or text document can become a story too: press **Open a document**. **Voices** reads any text or document aloud and saves the recording.

**Queue** can pause, move a job to the front and repeat one that failed.

**Learn** has a one-minute video, a full video, the steps, common questions and a guided tour. The videos were made with the presentation maker.

## Presentations

![Slides in a presentation](docs/slides.png)

In **New**, choose **Presentation**. Type a topic or open your notes, and pick a length: summary (1 minute), normal (3), long (8) or more. The AI writes the slides, a voice explains them, and words, charts and pictures move in as they are mentioned.

- Pictures can be drawn here, come from Gemini or your own files, or be left out. Words only needs no graphics card.
- **Bring the pictures to life** turns them into AI clips, which takes much longer.
- **Save as PowerPoint** makes a `.pptx` with the same slides, which you can edit. The spoken words are in the notes. It was checked with a program that reads PowerPoint files, but not in PowerPoint itself.
- The AI is told to use only numbers from your notes. Check facts and numbers before you present.

## How a film is made

1. **Story.** Write a paragraph and choose the style, length and shape.
2. **Script.** The director writes the cast, scenes, shots and dialogue. You check it.
3. **Pictures.** Each character is drawn first, and those faces guide every shot. You check them.
4. **Clips.** Each picture becomes a clip with speech and lip movement.
5. **Film.** Clips, voices, subtitles, music and title cards are joined into one MP4.

Turn off the two checks in **Options** and it goes from paragraph to film without stopping.

### Pictures from Gemini

Open **Gemini pictures** in a project. Copy a prompt, paste it into Gemini, copy the picture it makes, come back and press Ctrl+V. You can also drop files or paste a link to a picture. **Add many pictures** matches files named like `S01_SH02` to their shots. The film carries on by itself once every picture is there.

### Better pictures

**Versions** under a picture keeps every one ever made for it. **Draw 3 more** adds others to choose from; the one in use stays until you take another.

### Another chatbot as the director

In **Story**, copy the instructions into ChatGPT, Gemini or Claude and paste the answer back.

## How long it takes

Clips are the slow part. **Fast clips** is the quickest engine with speech: one person measured [30 seconds of video in about 8 minutes](https://github.com/rio-ap/ltx25_8gbvram_msr_optimized) at 1152×640 on an RTX 5060 with 8 GB and 32 GB of memory. This app uses the same model files and settings, but hasn't been timed on that card. At that speed the clips of a 2-minute film take roughly half an hour.

To go faster:

- **Bring the pictures** from Gemini, so the card only makes clips.
- Choose **Fewer pictures**: when the same people stay on screen, a shot starts from the last frame of the one before.
- Set **Time for making clips**. Shots where people talk are animated first, and what doesn't fit becomes a moving picture.

Every job shows its progress and time left, and each film shows when it will be ready. The first numbers are guesses; they get exact once your computer has made a few.

With the video engine (FreeVideo) on an 8 GB card, people report about 8 to 13 minutes for a 10-second clip at 960×544, and 15 to 21 minutes at 1344×768. At 960×544, a 2-minute film is therefore an evening or a night, and a 20-minute film is several days. The app replaces its first guess with your own PC's speed after a few clips. Start with a 30-second film in Draft. When the card gets hotter than the limit in Settings (82 °C), the app lets it rest between clips.

## Your files

- Movies: `Adatech AI Gen` in your Videos folder (Movies on a Mac), one folder each. Deleted movies go to `.trash` there.
- Engines, settings and logs: `%LOCALAPPDATA%\Adatech AI Gen` on Windows, `~/.local/share/adatech-ai-gen` on Linux, `~/Library/Application Support/Adatech AI Gen` on a Mac. Engines can go on another disk; choose it in Setup before you install.
- API keys are saved as plain text in `settings.json` in that folder.

## Run or build from source

```powershell
pip install -r requirements.txt
python app.py
python -m unittest tests.test_app      # pretend engines, no graphics card needed
pip install pyinstaller
python build.py                        # Windows, Linux and Mac files; needs Inno Setup for the installer
```

The Android app is in `mobile/android`, with its own `build.py`.

`7zr.exe` in `tools` unpacks ComfyUI. Running from source needs ffmpeg on the PATH.

## Licences

The source code is MIT. The engines, models and the packaged app have their own terms: see [THIRD_PARTY.md](THIRD_PARTY.md). The MiniMax H3 licence limits where and how the video model may be used, so read it before you publish or sell films.
