# Changelog

## [0.2.0](https://github.com/jimmywatford28-bot/waraqa-web_ui/compare/v0.1.2...v0.2.0) (2026-12-24)


### Features

* add local web interface (waraqa web) ([7cc1ac6](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/7cc1ac69de4e6070dfd144d1ab04d0f6e15a39f8))
* batch projects for folders of PDFs ([b759f35](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/b759f35c4b3a19307c4affb20eb3003063f7846e))
* choose what to leave out of exports after the run ([126c519](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/126c519b71bc3dd632dd74f7483695ba4d0319f5))
* choose what to leave out of exports after the run ([186f635](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/186f635330c6c82853f5036cb105679bf2ba181a))
* correct the type of a line from the page view ([8984e18](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/8984e188aaaf985560dcba3b2ce198039ca24caf))
* correct the type of a line from the page view ([d241926](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/d2419261fb5591a7397084d7b8dbcdc390a650aa))
* export exclusions, model and output folders, and a desktop app ([9813ce8](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/9813ce88ff02100c9a88168a30e68422445b58ea))
* keep a project in its results folder, so another computer can open it ([1bc4988](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/1bc4988841e5f0b718863b1516fe7b6d510c6699))
* local web interface and desktop app ([780526c](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/780526c5869b44a359476726363fc56d5a3ab3aa))
* open a project on another computer ([5552c2d](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/5552c2d2eff3e4fee1652c6f0781c315f8ad332c))
* read a folder of PDFs as a project and review it book by book; build for Linux only for now ([21cb258](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/21cb25875fc16ba1f7442d80907898468773a461))


### Bug Fixes

* address all 42 deep-dive audit findings and benchmark overlap audit ([#2](https://github.com/jimmywatford28-bot/waraqa-web_ui/issues/2)) ([e2cafa9](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/e2cafa90793e15fa19d52de7220103b2743e9d25))
* build the Intel Mac app from prebuilt wheels; require macOS 15 ([37c0c6e](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/37c0c6e9e4c7c81a2c0732d8906fc5b3fbef5492))
* keep the page in place when a book of a project is opened ([772be00](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/772be005cc4809de92a16e43bb6ff5c748148e8a))
* keep the paragraph break after a heading corrected to body text ([9b1867d](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/9b1867def1845a11a491bd8fce1596b7553bb67d))
* keep the side column from running under the results in the desktop app; pause the Mac builds ([189e3d6](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/189e3d622aa59d33b0f915df43e52f607500a462))
* keep worker processes from hanging on Windows; show desktop build errors ([2e766a4](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/2e766a4ee173e6bb093ce3801e2b9d798d3e0165))
* **ocr:** compare spaced digits in printed order and preserve tight delimiters ([3a3984e](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/3a3984e6e9b5cef5d0b2772a8a7a7f894c827341))
* **ocr:** compare the whole stroke with neighboring text baselines ([aed4680](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/aed46801b04440f4098d74eb442a133f3d51dd97))
* **ocr:** distinguish slashed dates from table decimal marks ([1badb1c](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/1badb1c6622020331d5e07e5eb918bafc21d7a8d))
* **ocr:** guard dash recovery against descenders and page layout changes ([35c42cd](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/35c42cdf4387ecc531ec3c3a8eccfa727a0c6bce))
* **ocr:** ignore whitespace in competing visual letter readings ([6fa8bc4](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/6fa8bc41588aa16e1e2dc9fdd626b1d52ce4fe7c))
* **ocr:** keep joined digit strokes out of the frame fit ([265a406](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/265a406d84888650276572f512f04523632d8e07))
* **ocr:** keep recovered dashes in their printed rows when peers fall outside the table ([db6d00e](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/db6d00eeca009fe6f2e4d71ee031363701a6add5))
* **ocr:** keep single-pixel digit contacts out of sloping table rules ([54310de](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/54310defa7d841b198d7d6ba0a27b515909fb0a4))
* **ocr:** preserve enclosing signs and use local paper for decimal views ([8302994](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/83029943847185aa326ecccd1d13a346d77abc48))
* **ocr:** preserve printed punctuation and verify close cell borders ([a23c957](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/a23c957630642e23bb1d63ee8d152522f6e13aeb))
* **ocr:** recover isolated dashes in ruled tables ([#17](https://github.com/jimmywatford28-bot/waraqa-web_ui/issues/17)) ([977b017](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/977b017cc94ca7a259131f641c02da6268d2f29b))
* **ocr:** recover missed dash marks in closed table cells ([d010018](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/d010018e7af15ad5fa655f922dd97a43569ca0f3))
* **ocr:** recover missed neighbors alongside detected dashes and test peer selection ([561f858](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/561f85824c856d7a2156b0fedabdefc64c079111))
* **ocr:** reject attached digits and spaced numeric disagreements ([72e1d19](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/72e1d196365766aad47b2256bc362df5a34421cb))
* **ocr:** reject letter strokes that flare below the digit baseline ([8a56c74](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/8a56c74b1ad0160dd495d23ab14a89e996a0a59b))
* **ocr:** require consistent numeric evidence for isolated table marks ([8a5ced6](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/8a5ced6139a12529bda852b5a03669660a9d2fbd))
* **ocr:** retry isolated Arabic-Indic decimal readings in tables ([71d8b29](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/71d8b29c4c080ee6b550d36352e7437a18dab25e))
* **ocr:** retry isolated decimal readings within retained tables ([#15](https://github.com/jimmywatford28-bot/waraqa-web_ui/issues/15)) ([8daef85](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/8daef85c587c5b72cb8e8e1a55941616b1d59632))
* **pdf:** keep Arabic vowel marks and line fragments together in scanned text ([4d6c702](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/4d6c70245ec60fa4815d8e3ded79b6a504dbacfb))
* **pdf:** keep Arabic vowel marks and quoted passages searchable ([cd13da7](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/cd13da7684d6397cfc53945b3e48f8361a590cd4))
* **pdf:** keep word spaces independent of Arabic marks across readers ([5e56a88](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/5e56a88cd1ffcf9b458f0b8c473a4c50ee43e259))
* **pdf:** preserve hyphen selection and stacked marks across readers ([8571aa5](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/8571aa5dc91d68175969dfeb6febef4cf384e52a))
* **pdf:** preserve sparse Arabic cells and word selections across readers ([ba4e621](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/ba4e62147962cb0e0477ff51de21ffc4e4969b2d))
* **tables:** align mildly tilted grids and bridge small rule gaps ([66fbb14](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/66fbb14c15d9a3260f0f78fc147e98beaade77f8))
* **tables:** bound edge corrections using the width of interior dots ([f11745d](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/f11745d108d933438bd208cba930a2f3eaf8a584))
* **tables:** bound whole breaks and keep partial strokes off the page edge ([51a5606](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/51a560618663618b146d49a9fc28422f1f93b460))
* **tables:** check dot spacing across long labels on compressed pages ([b45ec08](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/b45ec088b415699dfe5b5876e83c6a115213bd02))
* **tables:** check long separator traces within each occupied cell ([575985e](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/575985ecc17c02c965b720b779339fa29632760f))
* **tables:** corroborate sparse rules across narrow columns ([54e80e3](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/54e80e32af53cbf1bf5e6386625fb46fb5db1a12))
* **tables:** discard redundant column cuts under padded detector boxes ([922081d](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/922081db8ad477751b4aedb2cb5e10f5af3cae9e))
* **tables:** distinguish a centered zero from a lone separator dot ([0ff5c35](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/0ff5c35e14103db0fc300558b662559ff1f0f858))
* **tables:** distinguish crossing labels from divider remnants ([d03db51](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/d03db51769c636f2dd1b64433d438ca9a87587dd))
* **tables:** distinguish merged cells from blanks and recover surplus rows ([55add4e](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/55add4eb547ca00a78bbad93a30fd39d7dd3f846))
* **tables:** distinguish padded labels from dotted row separators ([723099f](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/723099f4935e1d4d67017950d1c32c378599993c))
* **tables:** follow mildly tilted rules and tolerate small gaps ([#14](https://github.com/jimmywatford28-bot/waraqa-web_ui/issues/14)) ([82c1ca0](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/82c1ca0c4fbe8a0b54f82029f701568f3cc6a419))
* **tables:** keep nearby letter dots from shifting a fractional rule ([09d8c66](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/09d8c66ac54f11cd229b8e24bb4683463d670268))
* **tables:** keep rule coverage relative to the full cell width ([af6d36f](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/af6d36fe58632a8c919d29e1478d07d99391de55))
* **tables:** match lines to predicted grid row-first and order cell lines top-to-bottom ([#11](https://github.com/jimmywatford28-bot/waraqa-web_ui/issues/11)) ([4ffe9bb](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/4ffe9bb3446b371866e59385fe1034d4d2e1c373))
* **tables:** measure blank gaps between staggered dot centers ([c5bcfb8](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/c5bcfb8b32065fd29275bba68bf0bf3682a9a8e4))
* **tables:** measure clipped dot runs once and reject mismatched specks ([e669fc5](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/e669fc50bbb5ba51e95edfc61453906782133a3b))
* **tables:** measure dot alignment once and check gaps through touching labels ([c5da6a0](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/c5da6a05f562b59c4cf78cfd8daec99ef76aaf0a))
* **tables:** order tilted cell fragments in the verified row frame ([3fcb8c2](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/3fcb8c2a79fd0a7e186e7e76d570266a1809f370))
* **tables:** place recovered dashes without regrouping detected lines ([37bc317](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/37bc31731b002c17a713ec96b210a9450791ff49))
* **tables:** preserve blank rows behind sparse dotted separators ([baac6db](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/baac6dbbca4f4d2d3fcfc6d24b0397b301086e4a))
* **tables:** preserve dotted rules under wide text boxes ([3451b57](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/3451b578d607514d0cae82e03f95d803a99df55b))
* **tables:** recover missing spans and reject a surplus row in closed grids ([#16](https://github.com/jimmywatford28-bot/waraqa-web_ui/issues/16)) ([7aae5f6](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/7aae5f6c2691eaecb0b2034674c4dd473a658c48))
* **tables:** reject dark glyphs beside faint dotted leaders ([4edbe86](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/4edbe86d04cf894844414c032de3cfe0c58f9a05))
* **tables:** require three whole dots before corroborating a neighboring pair ([728fcc6](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/728fcc65416ee313be2e2636e327c281836f21cf))
* **tables:** retain dotted borders touching edge-aligned labels ([a43b7db](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/a43b7db4a9e8f5e3735f771ec8a808f165d50634))
* **tables:** validate short dot patterns against the full ink band ([1c84d68](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/1c84d68f931ef99b7f28ecbc685d7665e3d534e0))


### Documentation

* add Qari card-sampling sensitivity results ([778eae0](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/778eae05db3fea5cd3e7d3fc1104535e79d3cb7d))
* **benchmarks:** explain Gemini's Printed-5 average under the README table ([#40](https://github.com/jimmywatford28-bot/waraqa-web_ui/issues/40)) ([2e3eff4](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/2e3eff45614d9c2c0d44189faa6a71556ca032b4))
* **eval:** add a reproduction guide, pinned package versions and the Tesseract image ([72ae27d](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/72ae27da8b0089cdb2afc4034b0ff5fe1cbcb42d))
* **eval:** point the benchmark bundle links at the v0.1.2 release ([ac08940](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/ac08940d7332e5a15a47daf7ee216875997b554d))
* publish full-suite benchmarks, contamination audit and chart ([258f8b8](https://github.com/jimmywatford28-bot/waraqa-web_ui/commit/258f8b8cd26c098083f95d105f4b730ad51a97f5))

## [0.1.2](https://github.com/ieasybooks/waraqa/compare/v0.1.1...v0.1.2) (2026-12-14)


### Bug Fixes

* address all 42 deep-dive audit findings and benchmark overlap audit ([#2](https://github.com/ieasybooks/waraqa/issues/2)) ([e2cafa9](https://github.com/ieasybooks/waraqa/commit/e2cafa90793e15fa19d52de7220103b2743e9d25))
