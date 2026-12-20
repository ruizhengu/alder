# Apple FoundationModels Context Budgeting

## User
[alder:node=tree_inference/apple_fm] What is the real token ceiling for Apple FoundationModels on macOS 26 when summarizing Chinese technical notes?

## Perplexity
Apple's on-device Foundation Models framework enforces a strict **4,096-token** total session window shared across system instructions, input prompts, schemas, and generated output [1].

For CJK text (Chinese, Japanese, Korean), tokenization approaches **~1 character per token** (vs. ~3–4 chars/token in English), so Alder must dynamically meter prompts with `tokenCount(for:)` before calling the model [2].

Sources:
[1] https://developer.apple.com/documentation/foundationmodels
[2] https://www.perplexity.ai/search/apple-foundationmodels-cjk
