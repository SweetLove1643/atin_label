# P7-2: SAM 2 interactor

Read `docs/07-ai-nang-cao.md` section 7.2. Extend the AI engine with the `interactor` kind, split image encoding from point decoding, and connect the existing magic wand tool to it.

- The embedding cache is bounded by count and memory, and is included in idle unload and the VRAM cap.
- Weights are not downloaded at run time. Provide a documented script that downloads them once, with a checksum. State the licence of the code and of the weights.
- Tests use a fake model.

Acceptance: engine tests in the container and backend tests pass.
