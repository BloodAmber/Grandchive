const {chromium} = require('../tools/ui-test/node_modules/playwright-core')
const path = require('node:path')
const assert = require('node:assert/strict')
const [origin,dir] = process.argv.slice(2)
assert(/^http:\/\/127\.0\.0\.1:[123]8780$/.test(origin))
assert(path.resolve(dir).startsWith(path.resolve('temp')+path.sep+'single-user-'))
async function run() {
  const browser = await chromium.launch({executablePath:process.env.WK_CHROME, headless:true,
    args:['--disable-crash-reporter','--disable-breakpad','--disable-logging']})
  try {
    for (const [locale,theme,width] of [['zh-CN','light',260],['en-US','dark',220],['zh-TW','dark',280],
                                        ['ja-JP','light',260],['ko-KR','dark',260],['ru-RU','light',260]]) {
      const ctx = await browser.newContext({locale,viewport:{width:1350,height:820}})
      await ctx.route('**/*', r=>new URL(r.request().url()).origin===origin?r.continue():r.abort())
      const page = await ctx.newPage()
      page.setDefaultTimeout(11000)
      const errors=[]
      page.on('pageerror',err=>errors.push(err.message))
      await page.addInitScript(({locale,theme,width})=>{
        for(const k of ['new-user-guide-done:v1','assistant-entry-guide-done:v0.9.0','contextual-guide-kb-list:v2',
                        'contextual-guide-chat:v1','contextual-guide-kb-detail:v1','contextual-guide-kb-create:v3','contextual-guide-tenant-models:v1'])
          localStorage.setItem('weknora:'+k,'1')
        if(['zh-CN','en-US'].includes(locale))localStorage.removeItem('weknora:new-user-guide-done:v1')
        localStorage.setItem('locale',locale)
        localStorage.setItem('WeKnora_anon_theme',theme)
        localStorage.setItem('sidebar_width',String(width))
      }, {locale,theme,width})
      const snap=async name=>{
        await page.waitForTimeout(340)
        await page.screenshot({path:path.join(dir,locale+'-'+name+'.png')})
      }
      const art=async selector=>{
        const img=page.locator(selector)
        await img.waitFor()
        await img.evaluate(el=>el.decode())
        assert.equal(await img.getAttribute('alt'),'Grandchive')
        const filter=await img.evaluate(el=>getComputedStyle(el).filter)
        assert.equal(filter.includes('invert(1)'),theme==='dark', [selector,filter,theme].join(' '))
        assert.doesNotMatch(await page.locator('body').innerText(), /WeKnora(?!\s?Cloud)/)
        assert.equal(await page.title(),'Grandchive')
        return img.boundingBox()
      }
      try {
        await page.goto(origin)
        await page.locator('.kb-list-container').waitFor()
        assert.equal(await page.locator('html').getAttribute('theme-mode'),theme)
        if(['zh-CN','en-US'].includes(locale)){
          const welcome=page.locator('.guide__brand')
          await welcome.waitFor()
          await welcome.evaluate(el=>el.decode())
          assert.match(await welcome.getAttribute('alt'),/Grandchive/)
          const filter=await welcome.evaluate(el=>getComputedStyle(el).filter)
          assert.equal(filter.includes('invert(1)'),theme==='dark')
          await snap('onboarding')
          await page.locator('.guide__skip').click()
          await page.locator('.guide').waitFor({state:'hidden'})
        }
        const logo=await art('.logo_box .logo')
        const actions=await page.locator('.logo_actions').boundingBox()
        assert(logo.width>=84 && logo.x+logo.width<=actions.x+0.2, JSON.stringify({logo,actions}))
        const assistant=page.locator('.logo_actions .assistant-button')
        const name=await assistant.getAttribute('aria-label')
        assert.match(name,/Grandchive/)
        const favicon=await page.locator('link[rel=icon]').getAttribute('href')
        assert.equal(favicon,'/favicon.ico?v=grandchive')
        await page.locator('[data-guide=nav-creatChat]').click()
        await page.locator('.welcome-logo').waitFor()
        if (locale==='zh-CN' || locale==='en-US') await snap('welcome')
        await art('.welcome-logo')
        assert.match(await page.locator('.welcome-logo').getAttribute('title'),/Grandchive/)
        await page.locator('.sidebar-toggle').click()
        await page.mouse.move(900,120)
        await art('.sidebar-emblem')
        if (locale==='zh-CN' || locale==='en-US') await snap('collapsed')
        await page.locator('.sidebar-toggle-item').press('Enter')
        await page.locator('.logo_box').click()
        await page.locator('.kb-list-container').waitFor()
        await assistant.click()
        await page.locator('.assistant-panel.is-open').waitFor()
        assert.equal(await page.locator('.assistant-panel.is-open').getAttribute('aria-label'),name)
        if (locale==='zh-CN') await snap('assistant')
        assert.deepEqual(errors,[])
        console.log('PASS',locale,theme,width,name,logo.width)
      } catch(e) {
        await snap('failed')
        console.error(page.url(),errors,(await page.locator('body').innerText()).slice(0,360))
        throw e
      } finally {await ctx.close()}
    }
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
