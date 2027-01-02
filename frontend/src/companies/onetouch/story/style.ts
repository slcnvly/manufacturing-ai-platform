// "주문 따라가기"의 모양. 발표 화면에서 멀리서도 읽히게 글자를 창 크기에 맞춰 키우고,
// 1366×768과 1920×1080에서 한 단계가 스크롤 없이 들어오게 한다(모든 크기는 em이다).
export const STYLE = `
.story { height: 100dvh; display: flex; flex-direction: column; overflow: hidden; background: #f3f6fa; color: #1d3045;
  font-size: clamp(13px, min(1.17vw, 2.12vh), 26px); line-height: 1.4; word-break: keep-all; }
.story button { font: inherit; }
.story .no { font-size: .8em; color: #566879; font-weight: 400; overflow-wrap: anywhere; }

.story-top { display: flex; align-items: center; gap: 1em; padding: .45em 1.25em; background: #fff; border-bottom: 1px solid #e3eaf3; }
.story-top h1 { font-size: 1.15em; margin: 0; white-space: nowrap; color: #144ea0; }
.story-top .pick { margin-left: auto; width: 26em; max-width: 45vw; font-size: 1em; }

.story-order { display: flex; align-items: center; gap: 1.1em; padding: .6em 1.25em; background: #144ea0; color: #fff; }
.story-order > div { min-width: 0; white-space: nowrap; }
.story-order small { display: block; font-size: .75em; color: #d3e0f5; }
.story-order b { font-size: 1.45em; line-height: 1.25; }
.story-order .chip { font-size: 1.15em; }
.story-order .site { flex: 1 1 auto; }
.story-order .site b { display: block; overflow: hidden; text-overflow: ellipsis; }

.chip { display: inline-flex; align-items: baseline; gap: .35em; border: 2px solid; border-radius: .5em; padding: 0 .5em; font-weight: 700; white-space: nowrap; background: #fff; }
.chip.off { border-style: dashed; color: #566879; border-color: #aab7c4; }
.chips { display: flex; flex-wrap: wrap; gap: .4em; }

.story-rail { display: flex; align-items: center; padding: .6em 1.25em .5em; list-style: none; margin: 0; }
.story-rail li { display: flex; align-items: center; flex: 1 1 0; min-width: 0; }
.story-rail li.here { flex-grow: 1.7; }
.story-rail li + li::before { content: '→'; flex: none; padding: 0 .3em; color: #8a9bad; font-weight: 700; }
.story-rail button { flex: 1; min-width: 0; display: flex; align-items: center; justify-content: center; gap: .4em; height: 2.6em; border-radius: .6em; cursor: pointer;
  border: 2px solid #cfd9e4; background: #fff; color: #566879; font-weight: 600; white-space: nowrap; }
.story-rail button.past { border-color: #389e0d; background: #e9f7e1; color: #237804; }
.story-rail button.here { height: 3.1em; border-color: #144ea0; background: #144ea0; color: #fff; font-size: 1.25em; font-weight: 700; box-shadow: 0 .2em .6em rgba(20,78,160,.3); }
.story-rail button:focus-visible, .story-go:focus-visible, .story-side button:focus-visible { outline: 3px solid #ffa940; outline-offset: 2px; }

.story-main { flex: 1 1 auto; min-height: 0; display: grid; grid-template-columns: 13.5em minmax(0, 1fr) 13.5em; gap: .9em; padding: .2em 1.25em .7em; }
.story-side { display: flex; align-items: center; min-height: 0; }
.story-side > button, .story-side > div { width: 100%; text-align: left; background: #fff; border: 2px solid #cfd9e4; border-radius: .8em; padding: .8em; display: flex; flex-direction: column; gap: .4em; color: inherit; }
.story-side > button { cursor: pointer; }
.story-side > button:hover { border-color: #144ea0; }
.story-side h3 { margin: 0; font-size: .95em; color: #144ea0; }
.story-side strong { font-size: 1.25em; line-height: 1.25; }

.story-card { min-height: 0; background: #fff; border: 2px solid #144ea0; border-radius: .9em; padding: .9em 1.1em; display: grid; grid-template-columns: minmax(0, 5fr) minmax(0, 7fr); gap: 1.2em; }
.story-card.wide { grid-template-columns: minmax(0, 4fr) minmax(0, 9fr); }
.story-say { display: flex; flex-direction: column; justify-content: center; gap: .9em; min-height: 0; min-width: 0; }
.story-say h2 { margin: 0; font-size: 2em; line-height: 1.2; }
.story-say h2 .no { display: block; font-size: .45em; margin-top: .2em; }
.story-say .say { margin: 0; font-size: 1.65em; line-height: 1.35; font-weight: 600; color: #144ea0; }
.story-say .who { margin: 0; font-size: 1.1em; }
.story-say .who b { background: #e3eaf3; border-radius: .4em; padding: .1em .5em; margin-right: .4em; }
.story-vals { display: flex; flex-wrap: wrap; gap: .6em; }
.story-val { border: 2px solid #cfd9e4; border-radius: .6em; padding: .3em .7em; background: #fff; }
.story-val small { display: block; font-size: .8em; font-weight: 600; }
.story-val b { font-size: 1.6em; line-height: 1.15; white-space: nowrap; }
.story-todo { border: 2px solid #fa8c16; background: #fff7e6; border-radius: .7em; padding: .6em .8em; display: flex; flex-direction: column; gap: .5em; align-items: flex-start; font-size: 1.1em; }

.story-paper { min-height: 0; min-width: 0; display: flex; flex-direction: column; border: 1px solid #cfd9e4; border-radius: .5em; background: #fbfcfe; padding: .7em .8em; overflow: hidden; }
.story-paper > header { display: flex; justify-content: space-between; align-items: baseline; gap: 1em; margin-bottom: .45em; font-weight: 700; }
.story-paper img { flex: 1 1 auto; min-height: 0; width: 100%; object-fit: contain; background: #fff; }
.story-paper table { width: 100%; border-collapse: collapse; background: #fff; }
.story-paper > header { font-size: 1.1em; }
.story-paper th { text-align: left; font-size: .95em; color: #566879; border-bottom: 2px solid #cfd9e4; padding: .35em .4em; white-space: nowrap; }
.story-paper td { border-bottom: 1px solid #e3eaf3; padding: .5em .4em; vertical-align: middle; font-size: 1.12em; }
.story-paper .num { text-align: right; white-space: nowrap; }
.story-paper tr.total td { border-top: 2px solid #1d3045; font-size: 1.25em; font-weight: 700; }
.story-paper .ok { color: #237804; font-weight: 700; white-space: nowrap; }
.story-paper .bad { color: #cf1322; font-weight: 700; white-space: nowrap; }
.story-empty { margin: auto; text-align: center; color: #566879; font-size: 1.1em; }

.story-foot { display: flex; align-items: center; justify-content: space-between; gap: 1em; padding: .5em 1.25em .7em; }
.story-go { min-width: 9em; height: 2.5em; border-radius: .6em; border: 2px solid #144ea0; background: #fff; color: #144ea0; font-weight: 700; cursor: pointer; }
.story .story-go { font-size: 1.25em; }
.story-go.main { background: #144ea0; color: #fff; }
.story-go:disabled { border-color: #cfd9e4; background: #f3f6fa; color: #8a9bad; cursor: default; }
.story-foot .open { font-size: .85em; }

.story-sum { flex: 1 1 auto; min-height: 0; padding: .9em 1.25em .5em; display: flex; flex-direction: column; gap: 1em; justify-content: space-evenly; }
.story-sum h2 { margin: 0; font-size: 2em; text-align: center; }
.story-chain { display: flex; align-items: stretch; margin: 0; padding: 0; list-style: none; }
.story-chain li { display: flex; align-items: center; flex: 1 1 0; min-width: 0; }
.story-chain li + li::before { content: '→'; padding: 0 .2em; color: #389e0d; font-weight: 700; font-size: 1.3em; }
.story-chain button { flex: 1; min-width: 0; align-self: stretch; display: flex; flex-direction: column; align-items: center; gap: .3em; text-align: center; cursor: pointer;
  border: 2px solid #389e0d; background: #fff; border-radius: .7em; padding: .6em .3em; color: inherit; }
.story-chain .icon { font-size: 2.6em; color: #237804; line-height: 1; }
.story-chain strong { font-size: 1.15em; }
.story-chain .no { font-size: .72em; }
.story-chain .chips { flex-direction: column; align-items: center; font-size: .9em; gap: .25em; margin-top: auto; }
.story-facts { display: grid; grid-template-columns: 1.3fr 1fr 1fr; gap: 1em; }
.story-facts > div { background: #fff; border: 2px solid #cfd9e4; border-radius: .8em; padding: .8em 1em; display: flex; flex-direction: column; gap: .2em; justify-content: center; }
.story-facts h3 { margin: 0; font-size: 1em; color: #144ea0; }
.story-facts b { font-size: 1.5em; line-height: 1.25; }

@media (max-width: 1000px) {
  .story { height: auto; min-height: 100dvh; overflow: visible; font-size: 15px; }
  .story-top, .story-order { flex-wrap: wrap; }
  .story-top .pick { margin-left: 0; width: 100%; max-width: none; }
  .story-order > div { white-space: normal; }
  .story-order .site { flex-basis: 100%; }
  .story-order .site b { white-space: normal; }
  .story-rail, .story-chain { flex-wrap: wrap; row-gap: .4em; }
  .story-rail li, .story-rail li.here, .story-chain li { flex: 1 1 24%; }
  .story-rail li + li::before, .story-chain li + li::before { content: none; }
  .story-rail button, .story-rail button.here { font-size: .9em; height: 2.8em; margin: 0 .15em; }
  .story-main, .story-card, .story-facts { grid-template-columns: minmax(0, 1fr); }
  .story-paper { overflow-x: auto; }
  .story-foot { position: sticky; bottom: 0; background: #f3f6fa; }
  .story-go { min-width: 6em; }
}`
