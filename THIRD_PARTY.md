# Other people's work used by Adatech AI Gen

Included in the installer:

- [FFmpeg](https://ffmpeg.org), GPL build by [BtbN](https://github.com/BtbN/FFmpeg-Builds). Run as a separate program.
- [7zr](https://www.7-zip.org), GNU LGPL and public domain. Run as a separate program.
- [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) (MIT), [ONNX Runtime](https://onnxruntime.ai) (MIT), [eSpeak NG](https://github.com/espeak-ng/espeak-ng) (GPL-3.0), [phonemizer](https://github.com/bootphon/phonemizer) (GPL-3.0), [pywebview](https://pywebview.flowrl.com) (BSD), [NumPy](https://numpy.org) (BSD), [segno](https://github.com/heuer/segno) (BSD), Python (PSF).
- `web/deck.zip`, the empty base of the PowerPoint files, is made from the default template of [python-pptx](https://github.com/scanny/python-pptx) (MIT, © 2013 Steve Canny).

The source code in this repository is MIT. Because the installer includes GPL-3.0 parts, the packaged app as a whole is distributed under GPL-3.0.

The Linux and Mac packages hold only this repository's code. On the first start they fetch [uv](https://github.com/astral-sh/uv) (MIT or Apache-2.0), Python, the Python packages above and [ffmpeg-static](https://github.com/eugeneware/ffmpeg-static) (GPL-3.0 builds) from their publishers.

The example films and story pictures in `web/samples` were made with this app (FLUX.2 Klein 4B, FastWan 2.2 5B and Kokoro). The people in them are invented.

Downloaded from their own publishers when you install the engines, under their own terms:

- [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp), MIT, the Vulkan and Mac engine. Its models: FLUX.2 Klein 4B, Qwen3-4B, FastWan 2.2 5B, UMT5-XXL and TAEHV, Apache-2.0 or MIT, and [Z-Image Turbo](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo), Apache-2.0. The FLUX.2 picture decoder comes from Comfy-Org's copy of FLUX.2; see its model page.

- [FreeVideo](https://github.com/FlashML-org/FreeVideo) by FlashML, Apache-2.0, release 0.7.6, unchanged. Adatech AI Gen starts it in the background and talks to its local API. It isn't made or endorsed by FlashML.
- MiniMax H3 weights, [community licence](https://huggingface.co/OpenVDN/vdn-minimax-h3/blob/main/LICENSE). It limits where and how the model may be used. Read it before you publish or sell anything.
- FastH3 Trim by [FastVideo](https://huggingface.co/FastVideo/FastVideo-FastH3-Trim-Comfy), made from MiniMax H3 and under the same licence.
- LTX-2.5 by [Lightricks](https://huggingface.co/Lightricks/LTX-2.5), [LTX-2.x community licence](https://github.com/Lightricks/LTX-2/blob/main/LICENSE-2_x). You accept its terms on Hugging Face. Companies that earn $10 million a year or more need a paid licence.
- Qwen-Image, installed by FreeVideo. See its model page for the licence.
- [ComfyUI](https://github.com/Comfy-Org/ComfyUI), GPL-3.0. FLUX.2 Klein 4B, Apache-2.0.
- [Ollama](https://github.com/ollama/ollama), MIT, and Qwen language models.
- [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) voices, Apache-2.0.

**Ready stories** come from [African Storybook](https://www.africanstorybook.org), as collected in [asp-source](https://github.com/global-asp/asp-source). Only texts under CC BY are used, and each one shows its writer. Name the writer when you publish a film made from it.

**Stories** also searches [Wikipedia](https://en.wikipedia.org) (text under CC BY-SA 4.0) and [Wikisource](https://en.wikisource.org). Check a page's own terms before you publish something that copies its words.
