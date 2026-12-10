"""Synthetic PDF image-proxy integration; Vite on 5173, no Firebase/remote media."""
from playwright.sync_api import sync_playwright
import os


with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, channel=os.environ.get('PLAYWRIGHT_BROWSER_CHANNEL') or None)
    page = browser.new_page()
    page.route('**/media-auth-test', lambda route: route.fulfill(content_type='text/html', body='''<html><body><script type="module">
      import RefreshRuntime from '/@react-refresh';
      RefreshRuntime.injectIntoGlobalHook(window);
      window.$RefreshReg$ = () => {};
      window.$RefreshSig$ = () => type => type;
      window.__vite_plugin_react_preamble_installed__ = true;
    </script></body></html>'''))
    observed = []

    def proxy(route):
        cors = {'Access-Control-Allow-Origin': 'http://127.0.0.1:5173', 'Access-Control-Allow-Headers': 'Authorization', 'Access-Control-Allow-Methods': 'GET, OPTIONS'}
        if route.request.method == 'OPTIONS':
            route.fulfill(status=204, headers=cors)
            return
        observed.append(route.request.headers.get('authorization'))
        route.fulfill(content_type='application/json', headers=cors, body='{"dataUrl":"data:image/png;base64,c3ludGhldGlj"}')

    page.route('**/api/image_base64?*', proxy)
    page.goto('http://127.0.0.1:5173/media-auth-test')
    page.wait_for_function('window.__vite_plugin_react_preamble_installed__ === true')
    result = page.evaluate('''async () => {
      const {resolveChartImageForPdf} = await import('/src/WritingFeedback.tsx');
      return resolveChartImageForPdf({id:'task-1',taskNumber:1,mediaUrl:'https://cdn.example.test/chart.png'},0,{},async ()=>'synthetic-token');
    }''')
    assert result == 'data:image/png;base64,c3ludGhldGlj', result
    assert observed == ['Bearer synthetic-token'], observed
    browser.close()
    print('PASS PDF chart token: Writing resolver -> image conversion -> proxy (synthetic browser fixture)')
