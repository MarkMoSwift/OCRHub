# Runtime attribution

- The source is based on [PaddleOCR-VL Local Web UI](https://github.com/egore4606/paddle-ocr-ui). The inherited source and assets retain their original copyright and MIT license, reproduced in [LICENSES/MIT.txt](LICENSES/MIT.txt). The OCRHub modifications include the authenticated Web workspace, CPU OCR worker, and deployment tooling, and are licensed under [Apache License 2.0](LICENSE).
- [RapidOCR 3.10.0](https://pypi.org/project/rapidocr/3.10.0/) is Apache-2.0. Its package license is installed with the wheel. The PP-OCRv5 mobile ONNX weights are PaddleOCR-derived work. The upstream model copyright belongs to Baidu and the applicable PaddleOCR rights holders. RapidOCR provides the ONNX conversion and registry entries. The [model notice](https://github.com/RapidAI/RapidOCR/blob/main/python/MODEL_LICENSES.md), [artifact registry](https://github.com/RapidAI/RapidOCR/blob/main/python/rapidocr/default_models.yaml), and [Apache 2.0 terms](https://www.apache.org/licenses/LICENSE-2.0) describe their provenance and redistribution terms.
- The [PaddleOCR recognition dictionary](https://github.com/PaddlePaddle/PaddleOCR/blob/main/ppocr/utils/dict/ppocrv5_dict.txt) is an upstream PaddleOCR resource under its [project license](https://github.com/PaddlePaddle/PaddleOCR/blob/main/LICENSE). The model downloader retrieves the two weights below from the fixed RapidOCR model release on ModelScope.

| ONNX file | SHA-256 |
| --- | --- |
| ch_PP-OCRv5_det_mobile.onnx | 4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae |
| ch_PP-OCRv5_rec_mobile.onnx | 5825fc7ebf84ae7a412be049820b4d86d77620f204a041697b0494669b1742c5 |

- [ONNX Runtime](https://github.com/microsoft/onnxruntime) is MIT. Python package versions and their packaged notices are recorded in the lock files and each distribution's metadata. Debian package copyright files, including the Poppler package notices, are installed under `/usr/share/doc` in the container images.
- Searchable PDF export uses [pypdf](https://pypi.org/project/pypdf/6.21.4/) and [ReportLab](https://pypi.org/project/reportlab/4.4.9/), both BSD-licensed. The Worker downloads the [Noto Sans CJK font](https://github.com/notofonts/noto-cjk/releases/tag/Sans2.004) at build time and retains the accompanying SIL Open Font License at `/opt/ocrhub-fonts/LICENSE`. The font may be embedded in generated PDFs.
