# Changelog

## [0.24.0](https://github.com/graphrefly/graphrefly-py/compare/v0.23.0...v0.24.0) (2026-12-14)


### ⚠ BREAKING CHANGES

* **GRAPH-ENVIRONMENT-RUNNER-PY:** the runner parameter of the six async factories, op.async_recipes and GraphReentryQueue.wrap_runner are removed; give the runner to Graph or restore_graph.
* subscribe, observe and retain return a stop to call (graphrefly-py:D16)
* retain is a subscription that ignores what it gets (graphrefly-py:D15)
* observe is an ordinary subscriber; the kernel hook goes (graphrefly-py:D15)
* **facade:** describe gives only id, kind, deps and quiet (graphrefly-py:D15)
* remove the unused DataIssue export (graphrefly-py:D14)
* tuple messages and one ctx.deps view in the public facade (graphrefly-py:D12)
* run the public facade on the Python kernel and drop the native engine (cut-over)

### Features

* **CHECKPOINT-COVERAGE-PY:** a transport source is refused as a live connection; a refusal test per class ([56a9f14](https://github.com/graphrefly/graphrefly-py/commit/56a9f147f108fd1384feaa9da0c341e865169daa))
* **checkpoint:** capture and restore kernel graphs (checkpoint phase) ([f4edd20](https://github.com/graphrefly/graphrefly-py/commit/f4edd203d87db04e62103916c0d9f4f83e98e934))
* **CURRENT-RULES-OPERATORS-PY:** async_recipes, explicit operator exports, operator API docs ([becfcb9](https://github.com/graphrefly/graphrefly-py/commit/becfcb983b6b3f8f0de2cd05444c454c8e0f8a7f))
* **CURRENT-RULES-OPERATORS-PY:** D32 to D34, and GRAPH-ENVIRONMENT-RUNNER-PY proposed ([bff02d8](https://github.com/graphrefly/graphrefly-py/commit/bff02d8e22c4935c17b13b61929d0dca3511ee3e))
* **CURRENT-RULES-OPERATORS-PY:** phase 1, the kernel on the current rule revisions ([b91b340](https://github.com/graphrefly/graphrefly-py/commit/b91b3407b58a1724d8dafde02728c859b43d16a5))
* **CURRENT-RULES-OPERATORS-PY:** phase 2, checkpoint on R-checkpoint@3 and the four modules ([bb98bcb](https://github.com/graphrefly/graphrefly-py/commit/bb98bcb8dac946d540532d3771edde6e2da968c7))
* **CURRENT-RULES-OPERATORS-PY:** phase 3, the operators package and the transform family ([66555cb](https://github.com/graphrefly/graphrefly-py/commit/66555cb0389d8ba8e5545a6cf33df6fcbb89cae8))
* **CURRENT-RULES-OPERATORS-PY:** phase 4 under D35; the trace report names only committed work ([ec7e34a](https://github.com/graphrefly/graphrefly-py/commit/ec7e34aa3842bdd31a9a6ea3299820a471415b81))
* **CURRENT-RULES-OPERATORS-PY:** the accumulate, compare and select families ([ccedda2](https://github.com/graphrefly/graphrefly-py/commit/ccedda256bb791879f4702f2dd0334b8ede0108d))
* **CURRENT-RULES-OPERATORS-PY:** the combine, notifier and gate families ([e6b1957](https://github.com/graphrefly/graphrefly-py/commit/e6b195771c8e8bca54286a632375b9041a068d96))
* **CURRENT-RULES-OPERATORS-PY:** the higher-order and recover families ([9b89b15](https://github.com/graphrefly/graphrefly-py/commit/9b89b15c54dad1a4835abf980286d1ba1065753e))
* **CURRENT-RULES-OPERATORS-PY:** the time and async families ([43b505d](https://github.com/graphrefly/graphrefly-py/commit/43b505d44914b5a58de6a90d2ffa7b45d48cf0ab))
* derived, effect and producer take a recipe (graphrefly-py:D18) ([ecccd11](https://github.com/graphrefly/graphrefly-py/commit/ecccd11ca914c8ca83071e422c89f3409e999ca0))
* **facade:** describe gives only id, kind, deps and quiet (graphrefly-py:D15) ([0ca5cb5](https://github.com/graphrefly/graphrefly-py/commit/0ca5cb5fde5066c1a4814db7c93aa6d6b02fdf50))
* **facade:** find by node id without activating (graphrefly-py:D15) ([f2d9d49](https://github.com/graphrefly/graphrefly-py/commit/f2d9d49ccdd7fc6f72a4de6ec466c33ae844ea7e))
* find nodes by name, getting a state as its State (graphrefly-py:D7) ([fb583d0](https://github.com/graphrefly/graphrefly-py/commit/fb583d07db19ab743e72a90cb9b95de9d642ea8d))
* **GRAPH-ENVIRONMENT-RUNNER-PY:** an async node takes the graph's reentry queue at each job ([c55d5d2](https://github.com/graphrefly/graphrefly-py/commit/c55d5d2b7f4565cde46754a5016644b79247d1b9))
* **GRAPH-ENVIRONMENT-RUNNER-PY:** the graph gives its async nodes their runner (D36) ([23d059a](https://github.com/graphrefly/graphrefly-py/commit/23d059a4d03c22e7728576504aa7f02b95a2700d))
* **kernel:** add lifetimes with setup, cleanup, signal and derived status (phase 4) ([0d9d4b8](https://github.com/graphrefly/graphrefly-py/commit/0d9d4b836865c78753f46d2825cc5887a7b8cb46))
* **kernel:** add quiet nodes, batch and wave fast paths (phase 2) ([8c1209a](https://github.com/graphrefly/graphrefly-py/commit/8c1209afb5d0f76c491f2dd812676975e1b79258))
* **kernel:** add request order, set with a function, replace and ctx.rewire (phase 5) ([1782d35](https://github.com/graphrefly/graphrefly-py/commit/1782d350f65fd7b9a17f32d39cc5da7f381c490f))
* **kernel:** add the Python kernel's closed message set and output checks (phase 1) ([b047037](https://github.com/graphrefly/graphrefly-py/commit/b047037cc9634aff56c2be2b89bcb16571221d63))
* observe is an ordinary subscriber; the kernel hook goes (graphrefly-py:D15) ([299e163](https://github.com/graphrefly/graphrefly-py/commit/299e163093a2f31db6fa89a6c19fac20ad1c397d))
* retain is a subscription that ignores what it gets (graphrefly-py:D15) ([bc23943](https://github.com/graphrefly/graphrefly-py/commit/bc23943be3d1c1137f23ae9c36e190b3821f6124))
* run the public facade on the Python kernel and drop the native engine (cut-over) ([a67822f](https://github.com/graphrefly/graphrefly-py/commit/a67822f29125a0f977e3d7f6ba2e9827265ffaaa))
* subscribe, observe and retain return a stop to call (graphrefly-py:D16) ([eaea012](https://github.com/graphrefly/graphrefly-py/commit/eaea01207ffd80aaaacdd0e7ec4b6b271c2a0f49))
* tuple messages and one ctx.deps view in the public facade (graphrefly-py:D12) ([936ea6d](https://github.com/graphrefly/graphrefly-py/commit/936ea6df1e0546a2a8b3aba67c2580bff71b916d))
* **wire:** bring back the wire bridge on the Python kernel (phase 6) ([38bf4fa](https://github.com/graphrefly/graphrefly-py/commit/38bf4fa704689a401ea28f204d37e11b4b88df22))
* **wire:** skip arrays for an ended edge at the gate (R-bridge@2, graphrefly:D804) ([6903058](https://github.com/graphrefly/graphrefly-py/commit/690305804c8662b57e515ac895f28d7ae22183b5))


### Bug Fixes

* **bridge:** retain runtime and index events across subscriptions (N3) ([0679f1b](https://github.com/graphrefly/graphrefly-py/commit/0679f1b218d6973ff002b58ff2aec40de8ff5b2f))
* **CHECKPOINT-COVERAGE-PY:** only what has no reference is a refusal's mark; the review's notes ([4e81528](https://github.com/graphrefly/graphrefly-py/commit/4e815283e3f7f1f527000fd3f2710bafbaed7cd4))
* **checkpoint:** a restore refuses a producer over a dependency before its factory runs ([9d1cf85](https://github.com/graphrefly/graphrefly-py/commit/9d1cf8546dc1de233ffa29fa31588a0d9b64fcd9))
* **checkpoint:** a restore refuses a producer over lifetime dependencies before its factory runs ([1ae5773](https://github.com/graphrefly/graphrefly-py/commit/1ae5773d97bc567d62618574f2952ce794a35b7a))
* **checkpoint:** admit complete snapshots before construction (QA2 Q3) ([97d077e](https://github.com/graphrefly/graphrefly-py/commit/97d077e2c3f56a1b3cfa6bb906c82b6b3329cedd))
* **checkpoint:** attribute factory failures to their node ([0cdf095](https://github.com/graphrefly/graphrefly-py/commit/0cdf09508999f446b10592e7add01efbb51a02bc))
* **checkpoint:** refuse a node as not restorable, with its id and why ([dc1e306](https://github.com/graphrefly/graphrefly-py/commit/dc1e306f8534c63ba274d970b60e00f23c21da01))
* **checkpoint:** reject truncated lifetime and received records ([0c2ee53](https://github.com/graphrefly/graphrefly-py/commit/0c2ee536087021a6a18ea0643886c0a96325c8ca))
* **checkpoint:** unify node refusal reasons across runtimes (N7) ([b58a001](https://github.com/graphrefly/graphrefly-py/commit/b58a001179aacda260d983a28179aa056c29954b))
* **checkpoint:** use the shared refusal for nested recipe lookups ([68c16c3](https://github.com/graphrefly/graphrefly-py/commit/68c16c33197f62a185cb7430e7c847188b96df80))
* **checkpoint:** validate local-only node contents at capture (N5) ([a21c4c6](https://github.com/graphrefly/graphrefly-py/commit/a21c4c6dc52d34021311109c27e0267b09fc92ff))
* **ci:** require pinned canonical bridge fixtures (N9) ([c717979](https://github.com/graphrefly/graphrefly-py/commit/c717979bc0739d14a284cfbd6122d6e3c620f208))
* **ctx:** expire dependency views with their invocation (D808) ([ab84501](https://github.com/graphrefly/graphrefly-py/commit/ab845019cae96b0824916f778d2179b0e83e8a2c))
* **CURRENT-RULES-OPERATORS-PY:** the kernel review's findings ([293b9df](https://github.com/graphrefly/graphrefly-py/commit/293b9df7a0ce57890d5324340c7e05a7d9cc9415))
* **CURRENT-RULES-OPERATORS-PY:** the last review's findings, and the advisor's notes on D32 to D34 ([6b42147](https://github.com/graphrefly/graphrefly-py/commit/6b42147a20bee8719b8f6de76e311355ec1899d3))
* **CURRENT-RULES-OPERATORS-PY:** the module review's findings ([b0ab47f](https://github.com/graphrefly/graphrefly-py/commit/b0ab47fe1aef67033ae8d794881347a74ee2a72d))
* **CURRENT-RULES-OPERATORS-PY:** the operator review's findings ([fdd9669](https://github.com/graphrefly/graphrefly-py/commit/fdd9669f5e5c25baad815664cd276552f41e0257))
* **CURRENT-RULES-OPERATORS-PY:** the re-review's findings on the review fixes ([42dcfca](https://github.com/graphrefly/graphrefly-py/commit/42dcfca3c60c6e738fdb57cfd4f4da5ce5bc18b5))
* **docs:** OPERATOR_RECIPES as a dict union, so its API page renders the same on every Python ([277f9f1](https://github.com/graphrefly/graphrefly-py/commit/277f9f12319a538de18cfb318539e369ede923ae))
* **facade:** a subscribe stop waits for the wave (graphrefly-py:D17) ([4de8e0e](https://github.com/graphrefly/graphrefly-py/commit/4de8e0e925679c7fe5e400fc0b99020bd0123927))
* **facade:** report subscriber failures, read definitions from the kernel (graphrefly-py:D11) ([d4c932e](https://github.com/graphrefly/graphrefly-py/commit/d4c932e7b8908187e98c3b270926036404a8c6d6))
* **FOUR-REPO-REVIEW-PY:** a restart owner cancels the timer of a retry that another attempt replaced ([09658cf](https://github.com/graphrefly/graphrefly-py/commit/09658cf51c0fd30edeec18a7987bda9108df1eda))
* **FOUR-REPO-REVIEW-PY:** the gate refuses a cause whose COMPLETE or INVALIDATE carries more than its type ([13a60b0](https://github.com/graphrefly/graphrefly-py/commit/13a60b051517bc1a67e8b32e14bc677e9d607ab7))
* **GRAPH-ENVIRONMENT-RUNNER-PY:** the independent review's low findings ([257ba90](https://github.com/graphrefly/graphrefly-py/commit/257ba90acc614cba575dc53ab05968314917c43c))
* **GRAPH-ENVIRONMENT-RUNNER-PY:** the re-review's notes on the review fixes ([e2372a8](https://github.com/graphrefly/graphrefly-py/commit/e2372a831f64b53f1e99c032b742a4a0783206aa))
* **kernel:** forward quiet invalidation before deferred error (QA2 Q1) ([5fee7f3](https://github.com/graphrefly/graphrefly-py/commit/5fee7f37c9df1444a7cd0bb910d556decb5b744a))
* **kernel:** keep late output independent of batch commit failure (D808) ([0e096e5](https://github.com/graphrefly/graphrefly-py/commit/0e096e507771487f42a0cc4bf15b3a6a6d524d39))
* **kernel:** publish quiet output and auto complete in one wave (N6) ([6387e45](https://github.com/graphrefly/graphrefly-py/commit/6387e45569cacb9b26261059f500a4f9a6919834))
* **kernel:** recheck topology, mark a quiet node's cone and refuse ended batch writes ([016365f](https://github.com/graphrefly/graphrefly-py/commit/016365f085bdffcf837dc5ac2d47a83395ecc7e3))
* **kernel:** stage batch writes in linear time ([8e8d92e](https://github.com/graphrefly/graphrefly-py/commit/8e8d92e466636ff6f67ea5ba5b83fa1e0074adff))
* **modules:** a restore refuses a holder or a restart owner whose control node is not a plain state ([0b64c58](https://github.com/graphrefly/graphrefly-py/commit/0b64c58ab9727426df23dd57740a5b97dcc99f35))
* **modules:** a restore refuses a restart owner whose inner is a plain state ([09815ae](https://github.com/graphrefly/graphrefly-py/commit/09815ae5be7ea4638e6f78f4d4c4b534feab5d5b))
* **py:** a live higher-order operator over a state in its inner's place is not restored ([b469ff1](https://github.com/graphrefly/graphrefly-py/commit/b469ff1a44342e4276683b25acb3fbd42fd6575e))
* **py:** a restore refuses a pausable whose lock is not a state, a relay over other than one node and a state given dependencies (graphrefly:D836) ([52bbfa5](https://github.com/graphrefly/graphrefly-py/commit/52bbfa581e43e6966b7a7652607578d4e36f611b))
* **py:** a restore's refusal over dependencies gives the shared reason (graphrefly:D836) ([620bff5](https://github.com/graphrefly/graphrefly-py/commit/620bff5c3382eebb387c7dc9f5d6921f96f9091e))
* **py:** an operator's own function checks its lifetime in a restore; retry and repeat refuse a state as inner ([176b7bb](https://github.com/graphrefly/graphrefly-py/commit/176b7bb205037789c02593179232eb1403854d80))
* **py:** the wire gate refuses a frame naming a message type or an edge by an unhashable value ([19a42f9](https://github.com/graphrefly/graphrefly-py/commit/19a42f94c05c0eaa8579e9d18203b630dc06627a))
* **release:** stay below 1.0 and build a clean sdist (graphrefly-py:D13) ([e8fbd42](https://github.com/graphrefly/graphrefly-py/commit/e8fbd424f5d1df74e79dfac13bd3c14ec41271e7))
* **REREVIEW-2-2026-12-09-PY:** the wire gate refuses a frame whose arrays or names it cannot read ([30afa7b](https://github.com/graphrefly/graphrefly-py/commit/30afa7b6ceb58e761103455824e800f926a5e7b5))
* **RESTORE-DEPS-PY:** a restore refuses a node over dependencies building it would not give it ([c78dbab](https://github.com/graphrefly/graphrefly-py/commit/c78dbab4149a67a981419ee51695ba2c7c804d70))
* **wire:** the gate refuses a frame with a name whose hash raises, whatever it raises, and goes on ([947d52f](https://github.com/graphrefly/graphrefly-py/commit/947d52fd41c89c44e9d459aac27cf5ecffaed7c0))
* **wire:** the gate takes a hashable str subclass as an edge id or a message type, and refuses one of the wrong type with a fixed reason ([76ae625](https://github.com/graphrefly/graphrefly-py/commit/76ae6257628c79921c29147d42a7080895e8f121))


### Performance Improvements

* **facade:** convert a callback Exception in one place ([314f289](https://github.com/graphrefly/graphrefly-py/commit/314f28967ef019b831ab72308d86a52beaf619a5))
* **facade:** skip isawaitable for plain values and the closed lock ([a5bce34](https://github.com/graphrefly/graphrefly-py/commit/a5bce3493f40206e5feb99163c3cb6da4afd0860))
* gate derived on a DATA bit, not on built wave arrays ([7d13772](https://github.com/graphrefly/graphrefly-py/commit/7d13772d213984860d5edd43daad3f030999faad))
* **kernel:** deliver, activate and deactivate iteratively (review Q15) ([9b53806](https://github.com/graphrefly/graphrefly-py/commit/9b538067a22681519526a34a175fa747d98446ce))


### Documentation

* **AGENTS:** add guidelines for project governance and cross-project permissions ([c75642d](https://github.com/graphrefly/graphrefly-py/commit/c75642d4dd4367492b7996d929458cf3003aa0e0))
* **AGENTS:** introduce new skills for BMAD build, checkpoint preview, and QA processes ([0d96c46](https://github.com/graphrefly/graphrefly-py/commit/0d96c4692adadc47f3c40397e32ef81f9abb1d4f))
* **api:** index the public wire event types ([9a3f7c0](https://github.com/graphrefly/graphrefly-py/commit/9a3f7c094313b7407f3aeb5d0a377fed1eb6cd7c))
* **authority:** route Python decisions locally ([f17a064](https://github.com/graphrefly/graphrefly-py/commit/f17a064f58155dc87b0c53e073e0af4a0ec02a05))
* **B142:** organize Python entrypoints and documentation map ([467e529](https://github.com/graphrefly/graphrefly-py/commit/467e5290f2000e39d688fcbf8f5e38c62466d77c))
* **CHECKPOINT-COVERAGE-PY:** the third review's note; a renew builds a new instance as the one before it ([c36524c](https://github.com/graphrefly/graphrefly-py/commit/c36524c512b4533173a136d1464805925d2efcec))
* drop native-engine and pre-0.1 wording ([f3a9bd6](https://github.com/graphrefly/graphrefly-py/commit/f3a9bd696d89e50aa74a8dcc821ce8dfe3cfcecd))
* **FOUR-REPO-REVIEW-PY:** derived's docstring names its contract, O-derived@2, and the generated API page with it ([65dcb1b](https://github.com/graphrefly/graphrefly-py/commit/65dcb1b2c96d0ee1a337794e72c3824ffeab3e2c))
* keep one copy of the quick start and release guide ([35be0ab](https://github.com/graphrefly/graphrefly-py/commit/35be0ab44f87d67df9924da6fb020f4e8e9fffd6))
* **plan:** record public restore refusal verification ([eb963e5](https://github.com/graphrefly/graphrefly-py/commit/eb963e52d2cc33c625d8cfe45631acd4a7dead36))
* **plan:** record QA2 verification and CI fixture pin ([88ec641](https://github.com/graphrefly/graphrefly-py/commit/88ec641f5cb29c200a8aec9efd7686867ee5885b))
* **plan:** record source-bound D808 repair verification ([bb9f517](https://github.com/graphrefly/graphrefly-py/commit/bb9f517e78cb62ba2c4e569c433c8f0c83d72ad1))
* **plan:** record the cut-over and phase 6 evidence on D797-KERNEL-PY ([c7a72eb](https://github.com/graphrefly/graphrefly-py/commit/c7a72eb274da48780e9cbbc2e6f797b5cd0ef2f1))
* **plan:** record the D797 review fixes and facade scenario evidence ([6f34006](https://github.com/graphrefly/graphrefly-py/commit/6f34006199b50d5ca319274b13545d3a8340ec95))
* **plan:** record the D805 graph layer and the D806 evidence ([8540893](https://github.com/graphrefly/graphrefly-py/commit/85408938f88bd5526cc4be7d00c602dd4bc68ed4))
* **plan:** register Python work ledger ([ae02053](https://github.com/graphrefly/graphrefly-py/commit/ae020538ed91ca1058a7c7632b80ca0651b9122a))
* **plan:** requalify C-1b under graphrefly:D804 on D797-KERNEL-PY ([2293a80](https://github.com/graphrefly/graphrefly-py/commit/2293a804d4a99c57b5ebbc5b5985d7dd9f8e6103))
* **plan:** sequence actual Python checkpoint coverage after migration ([2d8ee7f](https://github.com/graphrefly/graphrefly-py/commit/2d8ee7fb20ac4c1a39d6838bdd94f352123cccf9))
* **policy:** verify the built wheel instead of a maturin build ([f38e2c7](https://github.com/graphrefly/graphrefly-py/commit/f38e2c725bccdcf916d680a11c255d1e5e542be2))
* **py:** the API pages' source lines regenerated ([737536f](https://github.com/graphrefly/graphrefly-py/commit/737536f94710bd0173e02b40eb74a78c509c7cc5))
* **REREVIEW-2026-12-09-PY:** the generated API pages follow the restore changes: the pausable's recipe, source lines ([f7beae4](https://github.com/graphrefly/graphrefly-py/commit/f7beae48e48bd553df6416e5afed0a7812d70c7e))
* **REREVIEW-3-2026-12-09-PY:** the generated API page follows the module recipes' source line ([f488f9d](https://github.com/graphrefly/graphrefly-py/commit/f488f9d2a9062d4dab8ff92ec515b5dc1d1086bd))
* **RESTORE-DEPS-PY:** the generated API pages follow the restore changes: RecipeContext's deps, the module recipes, source lines ([c6d8140](https://github.com/graphrefly/graphrefly-py/commit/c6d8140571c6ef2f677a8e21002684b49c09b317))
* **work:** record Python graph naming removal evidence ([e7a2f32](https://github.com/graphrefly/graphrefly-py/commit/e7a2f32a5fecd3c23a6ff02152a455b1835704e2))
* **work:** record shared checkpoint reason verification (QA2) ([54d5156](https://github.com/graphrefly/graphrefly-py/commit/54d515644dea25720a7446503eee8ce182d46396))


### Code Refactoring

* remove the unused DataIssue export (graphrefly-py:D14) ([8c2f3b6](https://github.com/graphrefly/graphrefly-py/commit/8c2f3b636e0b70467f2a48583a50a23fd72e3d72))

## Changelog
