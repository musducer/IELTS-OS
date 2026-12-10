"""Run with Vite on port 5173 and PLAYWRIGHT_BROWSER_CHANNEL=msedge if needed."""
import os
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, channel=os.environ.get('PLAYWRIGHT_BROWSER_CHANNEL') or None)
    page = browser.new_page()
    page.route('**/flow-selection-test', lambda route: route.fulfill(content_type='text/html', body='<!doctype html><html><body></body></html>'))
    page.goto('http://127.0.0.1:5173/flow-selection-test')
    result = page.evaluate('''async () => {
      const {markEligibleSelection} = await import('/src/selectionHighlight.ts');
      const {applySelectionAnnotation, annotationHTML} = await import('/src/annotationLayers.ts');
      document.body.innerHTML = `<main class="exam-content-block"><div class="idp-flowchart-panel">
        <div class="idp-flowchart-node"><span id="first" class="highlightable-content" data-field="flowStep:0">Before <b>bold</b> text</span></div>
        <div id="arrow" class="idp-flowchart-arrow" aria-hidden="true">↓</div>
        <div class="idp-flowchart-node"><span id="second" class="highlightable-content" data-field="flowText:q1:before">Second <input id="answer" value="saved"> sentence</span></div>
      </div></main>`;
      const first = document.querySelector('#first'), second = document.querySelector('#second');
      const arrow = document.querySelector('#arrow'), answer = document.querySelector('#answer');
      const start = first.firstChild, end = second.lastChild;
      const range = document.createRange(); range.setStart(start, 3); range.setEnd(end, 5);
      const containers = markEligibleSelection(range);
      const selected = containers.map(c => [...c.querySelectorAll('.idp-temp-selection')].map(n => n.textContent).join(''));
      for (const container of containers) applySelectionAnnotation(container, 'HIGHLIGHT', '');
      const persisted = containers.map(c => c.innerHTML);
      const sameStructure = arrow === document.querySelector('#arrow') && answer === document.querySelector('#answer')
        && arrow.previousElementSibling.contains(first) && arrow.nextElementSibling.contains(second);
      const answerValue = answer.value;
      containers.forEach((c, i) => { c.innerHTML = annotationHTML(persisted[i]); });
      return {count: containers.length, selected, sameStructure, answerValue,
        restored: containers.map(c => c.querySelectorAll('.student-highlight').length),
        arrowCount: document.querySelectorAll('#arrow').length,
        inputCount: document.querySelectorAll('#answer').length};
    }''')
    print(result, flush=True)
    assert result['count'] == 2, result
    assert result['selected'] == ['ore bold text', 'Second  sent'], result
    assert result['sameStructure'] and result['answerValue'] == 'saved', result
    assert all(n > 0 for n in result['restored']), result
    assert result['arrowCount'] == result['inputCount'] == 1, result
    browser.close()
print('Flow-chart selection segmented without moving arrow or input')
