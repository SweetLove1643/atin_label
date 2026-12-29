# Third-party notices

ATIN Label is distributed under the GNU Affero General Public License v3.0 ([LICENSE](LICENSE)).

It is a modified version of CVAT. The CVAT code stays under the MIT License, with its copyright notices in the source files and in [licenses/CVAT-MIT.txt](licenses/CVAT-MIT.txt):

- Copyright (C) 2018-2022 Intel Corporation
- Copyright (C) 2022-2025 CVAT.ai Corporation

ATIN Label is not affiliated with or endorsed by CVAT.ai Corporation or Intel Corporation.

## AI engine

These are installed or downloaded when the engine is built or set up. They are not stored in this repository.

| Component | Used for | Licence |
| :-- | :-- | :-- |
| [Ultralytics](https://github.com/ultralytics/ultralytics) code | YOLO detectors, YOLO-World | AGPL-3.0 |
| YOLO and YOLO-World v2 weights published by Ultralytics | Detection, text search | AGPL-3.0 |
| [SAM 2](https://github.com/facebookresearch/sam2) code and weights | Interactive masks | Apache-2.0 |
| [CLIP](https://github.com/openai/CLIP) code and weights | Text search | MIT |
| [PyTorch](https://github.com/pytorch/pytorch) | Running the models | BSD-3-Clause |

Models that you upload yourself keep their own licence.

Python and JavaScript libraries are listed in `cvat/requirements/`, `model-hub/requirements.txt` and `yarn.lock`; each keeps its own licence.

## Running a modified version for other people

Section 13 of the AGPL-3.0 applies when people use a modified version over a network: they must be offered its source code.
