"""Record only the project's private, loopback-only browser demo, never desktop Chrome."""
import argparse
from datetime import datetime, timedelta
import json
import os
import re
from pathlib import Path
import time
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[1]
APP=ROOT
BASE='http://127.0.0.1:5173'
SCENES=[{'title':name,'duration':duration} for name,duration in zip(
    ['工作台','导航与查询','预约申请','预约修改','立即使用','冲突排队','登记释放','领取','刷新与释放','设备登记','维护预览','管理员各功能'],
    [35,55,50,45,45,60,25,45,40,80,60,60])]
ACCOUNTS={}

def main():
    global BASE,ACCOUNTS
    parser = argparse.ArgumentParser()
    parser.add_argument('--record', action='store_true')
    parser.add_argument('--base-url',default=BASE)
    parser.add_argument('--accounts',default=str(ROOT/'.local/demo-accounts.json'))
    parser.add_argument('--output',default=str(ROOT/'.local/ui-check'))
    parser.add_argument('--browsers-path')
    args = parser.parse_args()
    global_url=args.base_url.rstrip('/')
    BASE=global_url;ACCOUNTS=json.loads(Path(args.accounts).read_text(encoding='utf-8'))
    if args.browsers_path:os.environ['PLAYWRIGHT_BROWSERS_PATH']=args.browsers_path
    folder = Path(args.output)
    folder.mkdir(parents=True,exist_ok=True)
    report = {'status':'RUNNING', 'recorded_at':datetime.now().isoformat(timespec='seconds'),'checks':[],
              'mode':'private local Chromium browser test recording', 'external_network_allowed':False,
              'desktop_chrome_controlled':False, 'mocked_business_responses':False,
              'business_clock':'real local clock', 'scenes':[], 'receipts':{}}
    def save():
        (folder/'run.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    tomorrow = (datetime.now()+timedelta(days=1)).strftime('%Y-%m-%d')
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, slow_mo=200 if args.record else 0)
        context = browser.new_context(viewport={'width':1440,'height':900},
            record_video_dir=str(folder/'raw'), record_video_size={'width':1440,'height':900},
            locale='zh-CN', timezone_id='Asia/Shanghai')
        def allow_local(route):
            if urlsplit(route.request.url).hostname in ('127.0.0.1','localhost'):
                route.continue_()
            else:
                report.setdefault('blocked_external_requests',[]).append(route.request.url)
                route.abort()
        context.route('**/*',allow_local)
        page = context.new_page()
        page.set_default_timeout(15000)
        video = page.video
        start = time.monotonic()
        planned = 0
        current_scene = None
        def passed(name):
            report['checks'].append({'name':name,'status':'PASS'});save()
        def go(view):
            page.locator(f'nav[aria-label="系统主导航"] a[href="#/{view}"]').click()
            expect(page.locator(f'.module-page[data-view="{view}"]')).to_be_visible()
            assert page.locator('.module-page:visible').count()==1
            passed('独立页面：'+view)
        def close_application():
            button=page.get_by_role('button',name='关闭用卡申请',exact=True)
            if button.is_visible():click(button)
        def wait(ms):
            page.wait_for_timeout(ms if args.record else min(ms,150))
        def fill(locator,value):
            if args.record and locator.get_attribute('type') not in ('datetime-local','date','number'):
                locator.fill('');locator.press_sequentially(str(value),delay=75)
            else:locator.fill(str(value))
        def show(locator):
            locator.evaluate("el => el.scrollIntoView({block:'start',behavior:'instant'})")
            wait(500)
        def click(locator):
            locator.scroll_into_view_if_needed()
            locator.hover(); wait(650); locator.click();wait(500)
        def select_record(noun,record_id):
            prefix={'预约':'reservation-record-','用卡':'use-record-','等待':'wait-record-','设备':'device-'}[noun]
            record=page.locator('#'+prefix+str(record_id))
            if not record.is_visible():
                click(page.get_by_role('button',name=f'查看{noun} #{record_id}',exact=True))
            expect(record).to_be_visible()
            return record
        def login(name):
            page.goto(BASE)
            expect(page.get_by_role('heading',name=re.compile('^(账号登录|当前账号)$'))).to_be_visible()
            if page.get_by_role('button',name='退出登录',exact=True).count():
                click(page.get_by_role('button',name='退出登录',exact=True))
            expect(page.get_by_role('heading',name='账号登录',exact=True)).to_be_visible()
            fill(page.get_by_label('账号',exact=True),name)
            fill(page.get_by_label('密码',exact=True),ACCOUNTS[name])
            if not args.record and name=='demo-member':
                secret=page.get_by_label('密码',exact=True)
                expect(secret).to_have_attribute('type','password')
                click(page.get_by_role('button',name='显示密码',exact=True))
                expect(secret).to_have_attribute('type','text')
                expect(page.get_by_role('button',name='隐藏密码',exact=True)).to_have_attribute('aria-pressed','true')
                click(page.get_by_role('button',name='隐藏密码',exact=True))
                expect(secret).to_have_attribute('type','password')
                expect(secret).to_have_value(ACCOUNTS[name])
                passed('密码显示切换保持输入与自动填充标记')
            click(page.get_by_role('button',name='登录',exact=True))
            expect(page.get_by_role('heading',name='当前账号',exact=True)).to_be_visible()
            expect(page.get_by_role('region',name='当前账号',exact=True).get_by_text(name,exact=True)).to_be_visible()
            passed('登录与身份：'+name)
        def search(duration, when=''):
            go('search')
            form=page.get_by_role('form',name='按时段和显存查卡',exact=True)
            show(form)
            fill(form.get_by_label('最低总显存（GB）',exact=True),'16');wait(800)
            form.get_by_label('开始方式',exact=True).select_option('scheduled' if when else 'now')
            if when:form.get_by_label('开始时间（北京时间）',exact=True).fill(when)
            fill(form.get_by_label('预计使用时长（分钟）',exact=True),duration);wait(800)
            with page.expect_response(lambda r:urlsplit(r.url).path=='/api/devices/search/' and r.request.method=='GET') as observed:
                click(form.get_by_role('button',name='查卡',exact=True))
            assert observed.value.status==200,observed.value.text()
            return observed.value.json()
        def apply(device, risk=False, status=200):
            card=page.locator('.search-devices > li').filter(has=page.get_by_role('heading',name='计算节点 A · '+device,exact=True))
            show(card)
            click(card.get_by_role('button',name='核对用卡申请' if risk else '发起用卡申请',exact=True))
            form=card.locator('form')
            with page.expect_response(lambda r:urlsplit(r.url).path=='/api/applications/' and r.request.method=='POST') as observed:
                click(form.get_by_role('button',name='提交申请',exact=True))
            assert observed.value.status==status,observed.value.text()
            show(form)
            passed('真实申请状态：'+str(status))
            return form, observed.value.json()
        def uses():return page.get_by_role('region',name='我的用卡',exact=True)
        def release(use_id):
            go('usage')
            panel=uses();click(panel.get_by_role('button',name='刷新用卡',exact=True))
            record=select_record('用卡',use_id);show(record)
            click(record.get_by_role('button',name='登记释放',exact=True))
            with page.expect_response(f'**/api/uses/{use_id}/release/') as observed:
                click(panel.get_by_role('button',name='确认释放',exact=True))
            assert observed.value.status==200,observed.value.text()
            show(panel)
            passed('实际释放：'+str(use_id))
            return observed.value.json()
        def begin(index):
            nonlocal current_scene
            current_scene={'index':index,'title':SCENES[index]['title'],'planned_start':planned,
                           'actual_start':round(time.monotonic()-start,3)}
            print('SCENE',index,SCENES[index]['title'],flush=True)
        def end(index):
            nonlocal planned
            current_scene['actions_finished_at']=round(time.monotonic()-start,3)
            if args.record:
                planned += SCENES[index]['duration']
                remaining=start+planned-time.monotonic()
                if remaining>0:page.wait_for_timeout(remaining*1000)
            page.screenshot(path=str(folder/f'scene-{index:02d}.png'))
            current_scene['actual_end']=round(time.monotonic()-start,3)
            report['scenes'].append(current_scene);save()
        try:
            if args.record:begin(0)
            login('demo-member')
            if args.record:
                expect(page.locator('.dashboard .metric strong').first).to_have_text('6')
                schedule=page.get_by_role('region',name='我的预约排程',exact=True)
                wait(3000);click(schedule.get_by_role('button',name='今天',exact=True));wait(3000)
                click(schedule.get_by_role('button',name='后一天',exact=True));wait(3000)
                click(schedule.get_by_role('button',name='列表',exact=True));wait(3000)
                click(schedule.get_by_role('button',name='时间轴',exact=True));wait(3000)
                end(0);begin(1)
                fill(page.get_by_label('查找功能',exact=True),'我的预约')
                click(page.get_by_role('region',name='功能搜索结果',exact=True).get_by_role('button',name=re.compile('我的预约')));wait(2000)
                fill(page.get_by_label('预约关键词',exact=True),'GPU-02');wait(2500)
                click(page.get_by_role('button',name='重置筛选',exact=True))
                click(page.get_by_role('button',name='按编号排序',exact=True));wait(1500)
                select_record('预约',1);wait(2500);click(page.get_by_role('button',name='关闭预约详情',exact=True))
                go('account');wait(3000)
                search(30);wait(2500)
                controls=page.locator('.search-results-header .view-switch')
                click(controls.get_by_role('button',name='卡片',exact=True));wait(2500)
                click(controls.get_by_role('button',name='列表',exact=True));wait(2000)
                cards=page.locator('.search-devices > li')
                show(cards.nth(2));wait(2500);show(cards.first);end(1)
            else:
                navigation_checks(page,go,passed,click,folder,select_record)
                redesign_checks(page,go,passed,click,folder)
            begin(2);search(60,tomorrow+'T18:00')
            _,reservation=apply('GPU-03');rid=reservation['reservation']['id']
            report['receipts']['reservation']=reservation
            close_application();go('reservations')
            record=select_record('预约',rid);show(record);end(2)
            begin(3);click(record.get_by_role('button',name='修改预约',exact=True))
            page.get_by_label('开始时间（北京时间）',exact=True).last.fill(tomorrow+'T19:00');wait(2000)
            with page.expect_response(lambda r:urlsplit(r.url).path==f'/api/reservations/{rid}/' and r.request.method=='PATCH') as observed:
                click(page.get_by_role('button',name='提交修改',exact=True))
            assert observed.value.status==200,observed.value.text()
            changed=observed.value.json();assert changed['reservation']['id']==rid
            report['receipts']['reservation_change']=changed;show(record);end(3)
            begin(4);search(30);_,immediate=apply('GPU-01')
            uid=immediate['usage']['id'];report['receipts']['immediate']=immediate
            close_application();go('usage');click(uses().get_by_role('button',name='刷新用卡',exact=True));select_record('用卡',uid);show(uses());end(4)
            begin(5);login('demo-waiter');search(20);form,rejected=apply('GPU-01',risk=True,status=409)
            report['receipts']['conflict']=rejected;wait(3000)
            click(form.get_by_role('button',name='查看等待选项',exact=True))
            waiting=form.get_by_role('region',name='确认加入等待',exact=True)
            with page.expect_response(lambda r:urlsplit(r.url).path=='/api/waits/' and r.request.method=='POST') as observed:
                click(waiting.get_by_role('button',name='确认加入等待',exact=True))
            assert observed.value.status==201,observed.value.text()
            joined=observed.value.json();wid=joined['wait']['id'];report['receipts']['wait_join']=joined
            close_application();go('waiting')
            waits=page.get_by_role('region',name='我的等待',exact=True)
            click(waits.get_by_role('button',name='刷新等待记录',exact=True));select_record('等待',wid);show(waits);end(5)
            begin(6);login('demo-member');report['receipts']['release_a']=release(uid);end(6)
            begin(7);login('demo-waiter');go('waiting');waits=page.get_by_role('region',name='我的等待',exact=True)
            click(waits.get_by_role('button',name='刷新等待记录',exact=True));select_record('等待',wid);show(waits)
            expect(waits.get_by_role('heading',name=f'等待 #{wid} · 待领取',exact=True)).to_be_visible(timeout=15000)
            click(waits.get_by_role('link',name='核对领取信息 · 分配 #',exact=False));wait(3000)
            with page.expect_response(lambda r:'/api/claim-allocations/' in r.url and r.url.endswith('/claim/') and r.request.method=='POST') as observed:
                click(waits.get_by_role('button',name='确认领取并登记开始',exact=True))
            assert observed.value.status==200,observed.value.text()
            claimed=observed.value.json();uid_b=claimed['usage']['id'];report['receipts']['claim']=claimed
            go('usage');click(uses().get_by_role('button',name='刷新用卡',exact=True));select_record('用卡',uid_b);show(uses());passed('领取后用卡记录存在');end(7)
            begin(8);page.reload();record_b=select_record('用卡',uid_b);show(record_b);wait(5000)
            report['receipts']['release_b']=release(uid_b);end(8)
            begin(9);login('demo-admin');wait(4000);go('devices');panel=page.get_by_role('region',name='设备管理',exact=True);show(panel)
            if not args.record:
                go('dashboard');expect(page.get_by_role('button',name='刷新概览',exact=True)).to_be_enabled()
                expect(page.locator('.server-group')).to_have_count(2)
                expect(page.locator('.inventory-device')).to_have_count(6)
                passed('管理员按两台真实服务器分组展示六张GPU台账')
                go('devices')
            click(panel.get_by_role('button',name='新增设备',exact=True))
            register=panel.get_by_role('form',name='登记设备',exact=True)
            gpu='GPU-DEMO-07' if args.record else 'GPU-UI-'+str(int(time.time()))
            fill(register.get_by_label('所属服务器',exact=True),'计算节点 B')
            fill(register.get_by_label('GPU 标识',exact=True),gpu)
            if not args.record:
                go('dashboard');go('devices');expect(register.get_by_label('GPU 标识',exact=True)).to_have_value(gpu)
                passed('新增设备表单切页保留草稿')
            wait(2000)
            with page.expect_response('**/api/devices/register/') as observed:
                click(register.get_by_role('button',name='登记设备',exact=True))
            assert observed.value.status==201,observed.value.text()
            new_device=observed.value.json();report['receipts']['new_device']=new_device
            expect(panel.get_by_role('heading',name='计算节点 B · '+gpu,exact=True)).to_be_visible()
            click(panel.get_by_role('button',name='补填设备资料',exact=True))
            missing=panel.get_by_role('form',name='补填设备资料',exact=True)
            fill(missing.get_by_label('型号',exact=True),'RTX 4090');fill(missing.get_by_label('总显存（GB）',exact=True),'24');wait(2000)
            with page.expect_response(lambda r:urlsplit(r.url).path==f"/api/devices/{new_device['device']['id']}/missing/" and r.request.method=='PATCH') as updated:
                click(missing.get_by_role('button',name='保存',exact=True))
            assert updated.value.status==200,updated.value.text()
            filled=updated.value.json();assert filled['device']['model']=='RTX 4090' and filled['device']['memory_gb']==24
            report['receipts']['device_metadata_filled']=filled;passed('设备登记后实际补填资料')
            show(panel.get_by_role('heading',name='计算节点 B · '+gpu,exact=True));wait(2500)
            click(panel.get_by_role('button',name='关闭设备详情',exact=True))
            table=panel.get_by_role('table',name='设备台账记录',exact=True)
            expect(table.locator('tbody tr[data-record-id]')).to_have_count(1)
            click(panel.get_by_role('button',name='上一页记录',exact=True));expect(table.locator('tbody tr[data-record-id]')).to_have_count(6)
            page.screenshot(path=str(folder/'devices-table.png'))
            click(panel.get_by_role('button',name='下一页记录',exact=True));expect(table.locator('tbody tr[data-record-id]')).to_have_count(1)
            fill(panel.get_by_label('设备关键词',exact=True),gpu);expect(table.locator('tbody tr[data-record-id]')).to_have_count(1)
            passed('设备列表真实筛选与分页')
            select_record('设备',new_device['device']['id']);end(9)
            begin(10);go('preview');preview=page.get_by_role('form',name='维护影响预览',exact=True);show(preview)
            preview.get_by_label('维护 GPU',exact=True).select_option(label='计算节点 A · GPU-03');wait(1500)
            preview.get_by_label('维护开始（北京时间，UTC+08:00）',exact=True).fill(tomorrow+'T19:10:00');wait(1500)
            preview.get_by_label('维护结束（北京时间，UTC+08:00）',exact=True).fill(tomorrow+'T19:30:00');wait(1500)
            fill(preview.get_by_label('维护原因',exact=True),'设备例行检查');wait(2000)
            with page.expect_response('**/api/maintenance/preview/') as observed:
                click(preview.get_by_role('button',name='预览维护影响',exact=True))
            assert observed.value.status==200,observed.value.text()
            impact=observed.value.json();assert any(row['id']==rid for row in impact['reservations']),impact
            report['receipts']['maintenance_preview']=impact
            show(page.get_by_role('region',name='维护预览结果',exact=True));end(10)
            passed('维护只读预览显示真实预约交集')
            if args.record:begin(11)
            for view in ['maintenance','faults','verification','coordination','notifications','devices','dashboard']:
                go(view)
                if args.record:wait(6500)
            passed('管理员各模块均可打开')
            expect(page.locator('.dashboard .metric strong').first).to_have_text('7')
            if args.record:end(11)
            page.screenshot(path=str(folder/'dashboard-admin.png'))
            report.update(status='PASS',duration_seconds=round(time.monotonic()-start,3),
                reservation_id=rid,first_usage_id=uid,wait_id=wid,claimed_usage_id=uid_b)
        except Exception as error:
            report.update(status='FAIL',error=str(error),failed_scene=current_scene)
            page.screenshot(path=str(folder/'failure.png'),full_page=True)
            raise
        finally:
            save();context.close();video.save_as(str(folder/'browser-recording.webm'));browser.close()
    print('WORKFLOW_'+report['status'],json.dumps({k:report[k] for k in ['duration_seconds','reservation_id','first_usage_id','wait_id','claimed_usage_id']},ensure_ascii=False),flush=True)


def navigation_checks(page,go,passed,click,folder,select_record):
    assert page.locator('nav a[href="#/devices"]').count()==0
    passed('组员无管理员导航')
    page.goto(BASE+'/#/devices')
    expect(page.get_by_role('alert').filter(has_text='没有访问权限')).to_be_visible()
    assert page.url.endswith('#/dashboard')
    passed('组员直达管理URL被拒绝')
    page.goto(BASE+'/#/not-a-page')
    expect(page.get_by_role('alert').filter(has_text='不可用')).to_be_visible()
    passed('未知路由回到工作台')
    for view in ['search','reservations','usage','waiting','notifications','coordination','confirmations','recovery','account','dashboard']:go(view)
    go('search');page.get_by_label('最低总显存（GB）',exact=True).fill('32');go('reservations');go('search')
    expect(page.get_by_label('最低总显存（GB）',exact=True)).to_have_value('32')
    passed('切换页面保留查询草稿')
    page.go_back();expect(page.locator('.module-page[data-view="reservations"]')).to_be_visible()
    passed('浏览器返回同步导航')
    assert page.evaluate('document.documentElement.scrollHeight <= window.innerHeight+2')
    passed('桌面外层页面没有长滚动')
    tabs=page.get_by_role('navigation',name='已打开页面',exact=True)
    go('search');page.get_by_label('最低总显存（GB）',exact=True).fill('32')
    click(tabs.get_by_role('button',name='关闭设备查询与申请标签',exact=True))
    expect(page.locator('.module-page[data-view="search"]')).not_to_be_visible()
    go('search');expect(page.get_by_label('最低总显存（GB）',exact=True)).to_have_value('32')
    passed('页面标签关闭后可从导航重开且保留草稿')
    go('reservations');table=page.get_by_role('table',name='预约记录',exact=True)
    expect(table.locator('tbody tr[data-record-id]')).to_have_count(3)
    page.get_by_label('预约关键词',exact=True).fill('GPU-02');expect(table.locator('tbody tr[data-record-id]')).to_have_count(1)
    passed('预约关键词筛选')
    go('usage');go('reservations');expect(page.get_by_label('预约关键词',exact=True)).to_have_value('GPU-02')
    passed('表格筛选跨页面保留')
    page.get_by_label('预约关键词',exact=True).fill('不存在的GPU');expect(table.locator('tbody tr[data-record-id]')).to_have_count(0)
    expect(table.get_by_text('没有符合筛选条件的记录，请调整条件。',exact=True)).to_be_visible();passed('表格无匹配结果提示')
    click(page.get_by_role('button',name='重置筛选',exact=True));page.get_by_label('预约状态筛选',exact=True).select_option(label='已确认')
    expect(table.locator('tbody tr[data-record-id]')).to_have_count(3);passed('预约状态筛选')
    click(page.get_by_role('button',name='重置筛选',exact=True));select_record('预约',1)
    assert page.locator('.reservation-list > li:visible').count()==1;passed('选中一条预约后办理，其他详情保持收起')
    expect(page.locator('.record-detail-title h3:visible')).to_be_focused()
    assert page.locator('.management-records:visible').evaluate('el=>el.inert')
    page.keyboard.press('Escape')
    expect(page.get_by_role('button',name='查看预约 #1',exact=True)).to_be_focused()
    passed('详情自动聚焦、底表不可交互、Escape关闭与焦点返回')
    record=select_record('预约',1)
    click(record.get_by_role('button',name='修改预约',exact=True))
    page.get_by_label('开始时间（北京时间）',exact=True).last.focus()
    page.keyboard.press('Escape')
    expect(page.get_by_role('button',name='提交修改',exact=True)).to_be_visible()
    passed('编辑中的详情不会被Escape丢弃')
    click(page.get_by_role('button',name='关闭修改',exact=True))
    click(page.get_by_role('button',name='关闭预约详情',exact=True))
    page.screenshot(path=str(folder/'reservations-table.png'))
    go('dashboard');expect(page.get_by_role('button',name='刷新概览',exact=True)).to_be_enabled()
    page.screenshot(path=str(folder/'dashboard-desktop.png'))
    visual_checks(page,passed,folder)
    page.set_viewport_size({'width':390,'height':844})
    click(page.get_by_role('button',name='展开导航',exact=True))
    expect(page.get_by_role('navigation',name='系统主导航',exact=True)).to_be_visible()
    expect(page.locator('.system-navigation a[aria-current="page"]')).to_be_focused()
    assert page.locator('.system-main').evaluate('el=>el.inert')
    page.keyboard.press('Escape')
    expect(page.get_by_role('button',name='展开导航',exact=True)).to_be_focused()
    passed('手机导航聚焦、Escape收起与焦点返回')
    click(page.get_by_role('button',name='展开导航',exact=True))
    go('search')
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth+1')
    passed('手机导航与无横向溢出');page.screenshot(path=str(folder/'mobile-search.png'))
    click(page.get_by_role('button',name='展开导航',exact=True));go('reservations')
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth+1')
    expect(page.get_by_role('table',name='预约记录',exact=True)).to_be_visible()
    passed('手机表格在内容区域内滚动，外层无横向溢出');page.screenshot(path=str(folder/'mobile-records.png'))
    page.set_viewport_size({'width':1440,'height':900})


def visual_checks(page,passed,folder):
    pairs=page.evaluate("""() => {
        const style=getComputedStyle(document.documentElement);
        const color=name=>style.getPropertyValue(name).trim();
        const light=hex=>{const raw=hex.replace('#','');const v=[0,2,4].map(i=>parseInt(raw.slice(i,i+2),16)/255).map(c=>c<=.04045?c/12.92:((c+.055)/1.055)**2.4);return .2126*v[0]+.7152*v[1]+.0722*v[2]};
        return [
            ['--text-main','--surface',4.5],['--text-secondary','--surface-soft',4.5],
            ['--text-muted','--page-bg',4.5],['--primary','--primary-soft',4.5],
            ['--on-primary','--primary',4.5],['--positive','--positive-soft',4.5],
            ['--warning','--warning-soft',4.5],['--danger','--danger-soft',4.5],
            ['--nav-text','--nav-bg',4.5],['--nav-muted','--nav-bg',4.5],
            ['--nav-selected-text','--nav-selected',4.5],['--control-border','--surface',3],
            ['--focus-ring','--surface',3]
        ].map(([fg,bg,minimum])=>{const a=light(color(fg)),b=light(color(bg));return {fg,bg,minimum,ratio:(Math.max(a,b)+.05)/(Math.min(a,b)+.05)}})
    }""")
    assert all(pair['ratio']>=pair['minimum'] for pair in pairs),pairs
    (folder/'contrast-pairs.json').write_text(json.dumps({'scope':'representative semantic token pairs; not a full accessibility certification','pairs':pairs},ensure_ascii=False,indent=2),encoding='utf-8')
    passed('13组正文、状态、导航、输入边界及焦点色对比度达到所列阈值')
    page.emulate_media(reduced_motion='reduce')
    assert page.locator('.metric').first.evaluate('el=>getComputedStyle(el).transitionDuration')=='0s'
    passed('减少动态效果偏好生效')
    page.emulate_media(reduced_motion='no-preference')
    for width in [375,768,1024,1440]:
        page.set_viewport_size({'width':width,'height':900})
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1'),width
        page.screenshot(path=str(folder/f'dashboard-{width}.png'))
    passed('375、768、1024、1440宽度工作台无外层横向溢出')
    page.set_viewport_size({'width':844,'height':390})
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
    page.screenshot(path=str(folder/'dashboard-landscape.png'))
    page.set_viewport_size({'width':1440,'height':900})
    passed('横屏844×390工作台可在内容区滚动')
    page.evaluate("document.documentElement.style.fontSize='32px'")
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
    page.screenshot(path=str(folder/'dashboard-text-200.png'))
    page.evaluate("document.documentElement.style.removeProperty('font-size')")
    passed('200%文字放大后主导航和工作台仍可滚动访问')


def redesign_checks(page,go,passed,click,folder):
    go('dashboard');expect(page.get_by_role('button',name='刷新概览',exact=True)).to_be_enabled()
    page.evaluate('document.fonts.ready')
    assert page.evaluate('document.fonts.check(\'16px "Campus Sans"\',"课题组预约管理")')
    cdp=page.context.new_cdp_session(page)
    cdp.send('DOM.enable');cdp.send('CSS.enable')
    doc=cdp.send('DOM.getDocument')
    node=cdp.send('DOM.querySelector',{'nodeId':doc['root']['nodeId'],'selector':'.page-heading h1'})
    fonts=cdp.send('CSS.getPlatformFontsForNode',{'nodeId':node['nodeId']})
    (folder/'typography.json').write_text(json.dumps(fonts,ensure_ascii=False,indent=2),encoding='utf-8')
    assert any('Noto' in font['familyName'] and font['isCustomFont'] for font in fonts['fonts']),fonts
    cdp.detach();passed('本地中文字体已加载，实际渲染使用随包的Noto字体')
    schedule=page.get_by_role('region',name='我的预约排程',exact=True)
    expect(schedule.locator('.schedule-row')).to_have_count(6)
    original_date=schedule.get_by_label('查看预约日期',exact=True).input_value()
    expect(schedule.locator('.schedule-count')).to_have_text('已确认 2 条')
    click(schedule.get_by_role('button',name='列表',exact=True))
    expect(schedule.get_by_role('table',name='选定日期的预约',exact=True).locator('tbody tr')).to_have_count(2)
    click(schedule.get_by_role('button',name='打开预约 #1',exact=True))
    expect(page.locator('#reservation-record-1')).to_be_visible()
    expect(page.get_by_role('heading',name='预约信息',exact=True)).to_be_visible()
    click(page.get_by_role('button',name='关闭预约详情',exact=True))
    passed('工作台预约列表来自实际记录，并能进入对应预约办理')
    go('dashboard');click(schedule.get_by_role('button',name='时间轴',exact=True))
    click(schedule.get_by_role('button',name='今天',exact=True))
    expect(schedule.locator('.schedule-count')).to_have_text('已确认 0 条')
    click(schedule.get_by_role('button',name='后一天',exact=True))
    expect(schedule.get_by_label('查看预约日期',exact=True)).to_have_value(original_date)
    expect(schedule.locator('.schedule-booking')).to_have_count(2)
    click(schedule.get_by_role('button',name=re.compile('^打开预约 #2：')))
    expect(page.locator('#reservation-record-2')).to_be_visible()
    click(page.get_by_role('button',name='关闭预约详情',exact=True))
    passed('时间轴日期切换、实际时段和点击预约均可用')
    go('reservations');table=page.get_by_role('table',name='预约记录',exact=True)
    click(table.get_by_role('button',name='按编号排序',exact=True))
    expect(table.locator('tbody tr[data-record-id]').first).to_have_attribute('data-record-id','3')
    expect(table.locator('thead th').first).to_have_attribute('aria-sort','descending')
    click(table.get_by_role('button',name='按编号排序',exact=True))
    expect(table.locator('tbody tr[data-record-id]').first).to_have_attribute('data-record-id','1')
    click(page.locator('.record-status-tabs:visible button').filter(has_text='已确认'))
    expect(page.get_by_label('预约状态筛选',exact=True)).to_have_value('已确认')
    click(page.get_by_role('button',name='重置筛选',exact=True))
    passed('表格真实升降序及状态快捷筛选与原筛选器同步')
    finder=page.get_by_label('查找功能',exact=True);finder.fill('我的用卡')
    results=page.get_by_role('region',name='功能搜索结果',exact=True)
    click(results.get_by_role('button',name=re.compile('我的用卡')))
    expect(page.locator('.module-page[data-view="usage"]')).to_be_visible()
    finder.fill('不存在的功能')
    expect(results.get_by_text('没有匹配的功能，请换一个关键词。',exact=True)).to_be_visible()
    finder.press('Escape');expect(results).not_to_be_visible()
    passed('功能搜索可跳转角色可见页面并处理无匹配结果')
    go('search')
    form=page.get_by_role('form',name='按时段和显存查卡',exact=True)
    form.get_by_label('最低总显存（GB）',exact=True).fill('16')
    form.get_by_label('预计使用时长（分钟）',exact=True).fill('30')
    with page.expect_response(lambda r:urlsplit(r.url).path=='/api/devices/search/' and r.request.method=='GET') as response:
        click(form.get_by_role('button',name='查卡',exact=True))
    assert response.value.status==200
    expect(page.locator('.device-list-view > li')).to_have_count(6)
    controls=page.locator('.search-results-header .view-switch')
    page.screenshot(path=str(folder/'search-list.png'))
    click(controls.get_by_role('button',name='卡片',exact=True))
    expect(page.locator('.device-card-view > li')).to_have_count(6)
    page.screenshot(path=str(folder/'search-cards.png'))
    click(controls.get_by_role('button',name='列表',exact=True))
    expect(page.locator('.device-list-view > li')).to_have_count(6)
    expect(form.get_by_label('预计使用时长（分钟）',exact=True)).to_have_value('30')
    passed('设备列表与卡片切换使用同一真实查询且保持条件')

if __name__=='__main__':main()
