# Adatech AI Gen

Write one paragraph. The app writes the script, draws the pictures, turns them into clips with speech and sound, and puts the film together. It runs on your own Windows PC and is set up for graphics cards with 8 GB.

![The script, split into scenes and shots](docs/shots.png)

## Install

1. Run `Adatech-AI-Gen-1.0.0-windows-setup.exe`.
2. Leave "Install the AI engines" ticked. For the video engine, read the two licences and tick the box.
3. Open the app. It downloads everything else and shows the progress in **Setup**. You can close it during a download; it carries on next time.

Nothing else needs to be installed. FreeVideo, ComfyUI and Ollama run in the background without windows of their own, and stop when you close the app. Windows may say the installer comes from an unknown publisher, because it isn't signed: choose **More info**, then **Run anyway**.

![Setup on an 8 GB card](docs/setup.png)

| Part | What it does | Download | Disk space |
| --- | --- | --- | --- |
| AI Director (Ollama, Qwen) | Script, scenes and prompts | 8 GB | 13 GB |
| Kokoro voices | Narrator and spare voices | 0.1 GB | 1 GB |
| Video engine (FreeVideo, MiniMax H3, Qwen-Image) | Clips with speech, and pictures | 64 GB | 74 GB |
| ComfyUI with FLUX.2 Klein | A second picture engine, and your own workflows | 15 GB | 22 GB |

### What the PC needs

- For AI video: an NVIDIA RTX 30-series card or newer with 8 GB, driver 580 or newer, 16 GB of memory (32 GB is better) and an SSD with about 110 GB free.
- On a weaker PC you can still write scripts, bring pictures from Gemini and make films from moving pictures.

## How a film is made

1. **Story.** Write a paragraph and choose the style, length and shape.
2. **Script.** The director writes the cast, scenes, shots and dialogue. You check it.
3. **Pictures.** Each character is drawn first, and those faces guide every shot. You check them.
4. **Clips.** Each picture becomes a clip with speech and lip movement.
5. **Film.** Clips, voices, subtitles, music and title cards are joined into one MP4.

Turn off the two checks in **Options** and it goes from paragraph to film without stopping.

### Pictures from Gemini

Open **Gemini pictures** in a project. Copy a prompt, paste it into Gemini, copy the picture it makes, come back and press Ctrl+V. You can also drop files or paste a link to a picture. **Add many pictures** matches files named like `S01_SH02` to their shots. The film carries on by itself once every picture is there.

### Another chatbot as the director

In **Story**, copy the instructions into ChatGPT, Gemini or Claude and paste the answer back.

## How long it takes

Clips are the slow part. On an 8 GB card, people report about 8 to 13 minutes for a 10-second clip at 960×544, and 15 to 21 minutes at 1344×768. At 960×544, a 2-minute film is therefore an evening or a night, and a 20-minute film is several days. The app replaces its first guess with your own PC's speed after a few clips. Start with a 30-second film in Draft.

## Your files

- Movies: `Videos\Adatech AI Gen`, one folder each. Deleted movies go to `.trash` there.
- Engines, settings and logs: `%LOCALAPPDATA%\Adatech AI Gen`. Engines can go on another disk; choose it in Setup before you install.
- API keys are saved as plain text in `settings.json` in that folder.

## Run or build from source

```powershell
pip install -r requirements.txt
python app.py
python -m unittest tests.test_app      # pretend engines, no graphics card needed
pip install pyinstaller
python build.py                        # needs Inno Setup for the installer
```

`7zr.exe` in `tools` unpacks ComfyUI. Running from source needs ffmpeg on the PATH.

## Licences

The source code is MIT. The engines, models and the packaged app have their own terms: see [THIRD_PARTY.md](THIRD_PARTY.md). The MiniMax H3 licence limits where and how the video model may be used, so read it before you publish or sell films.
