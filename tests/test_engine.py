import unittest

from api.engine import RULE_VERSION, calculate, effective_signature, threshold


class RuleTests(unittest.TestCase):
    def test_market_summary_limits_by_language(self):
        from api import runtime
        self.assertEqual(runtime.MARKET_SUMMARY_LIMIT,499)
        self.assertIn('市场总结不超过499个字符',runtime.DEFAULT_RESEARCH_ZH)
        self.assertEqual(runtime.EN_MARKET_SUMMARY_LIMIT,1000)
        self.assertIn('1000-character limit including the rates context',runtime.DEFAULT_RESEARCH_EN)

    def test_language_analysis_failures_are_isolated(self):
        from unittest.mock import patch
        from api import engine
        with patch('api.engine.analyse',side_effect=[RuntimeError('zh failed'),None]) as run:
            engine.analyse_both(force=True)
        self.assertEqual([call.args for call in run.call_args_list],[(True,'zh'),(True,'en')])

    def test_boj_calendar_crosses_year_only_after_the_last_month(self):
        import datetime as dt
        from api import feeds

        html = '''<table><caption>Release Schedule</caption>
        <tr><th>Date</th><th>Time</th><th>Release</th></tr>
        <tr><td>Nov. 30</td><td>8:50</td><td>Monetary Base</td></tr>
        <tr><td>Dec. 10</td><td>8:50</td><td>Corporate Goods Price Index</td></tr>
        <tr><td>Jan. 5</td><td>8:50</td><td>Consumer Price Index</td></tr>
        </table>'''
        items = feeds.parse_boj_calendar(html, dt.date(2026, 12, 2))
        self.assertEqual([row[1] for row in items], ['2026-12-10', '2027-01-05'])

    def test_bok_weekly_calendar_assigns_january_dates_to_next_year(self):
        import datetime as dt
        from api import feeds

        text = '''12.30(수) 12.29(화) 12.28(월) 금융시장 동향
1.5(화) 1.4(월) 1.3(일) 경제전망 자료
'''
        items = feeds.parse_bok_calendar_text(text, 'https://www.bok.or.kr/schedule.pdf', dt.date(2026, 12, 30))
        self.assertEqual([row[1] for row in items], ['2026-12-30', '2027-01-05'])
        self.assertTrue(all(row[4] == 'calendar' for row in items))

    def values(self, sequence):
        return [{'value': value, 'amount': 2_000_000_000 if value > 0 else None} for value in sequence]

    def test_us_rates_use_real_yield_and_include_policy_probability_series(self):
        from api.engine import SECTORS, labels
        rates=next(sector for sector in SECTORS if sector.key=='rates')
        self.assertEqual(rates.primary,('real10',))
        self.assertEqual(rates.basis,'real_yield')
        self.assertIn('fed_hike_prob',rates.watched)
        self.assertIn('fed_cut_prob',rates.watched)
        self.assertEqual(labels('real_yield'),('实际利率下行','实际利率震荡','实际利率上行'))

    def test_market_summary_appends_actual_yield_and_same_meeting_policy_moves(self):
        from api.engine import policy_market_summary
        snap={'sectors':[{'id':'rates','evidence':{
            'real10':{'value':1.8,'previous':1.85,'previous_period':'2026-11-27'},
            'fed_hike_prob':{'value':96.9,'previous':97.4,'published':'2026-12-16','previous_period':'2026-11-26'},
            'fed_cut_prob':{'value':1.4,'previous':1.2,'published':'2026-12-16','previous_period':'2026-11-26'},
        }}]}
        summary='股票市场走势分化。'
        result=policy_market_summary(snap,summary)
        prefix='美国10年期实际利率1.80%（较11月27日降0.05个百分点），美联储12月16日会议市场隐含概率为加息96.9%（较前值降0.5个百分点）、降息1.4%（较前值升0.2个百分点）。'
        self.assertEqual(result,prefix+summary)
        self.assertEqual(result.count('12月16日'),1)
        snap['sectors'].append({'id':'cn_rates','real_rate_assessment':{
            'value':0.40,'change_since_previous_release':-0.30}})
        result=policy_market_summary(snap,summary)
        self.assertEqual(result,prefix+summary)
        self.assertEqual(result.count('。'),2)
        self.assertEqual(policy_market_summary({'sectors':snap['sectors'][1:]},summary),summary)

    def test_china_real_rate_proxy_uses_cpi_release_dates(self):
        from api.engine import china_real_rate_proxy
        yields=[
            {'period':'2026-09-10','value':1.8},
            {'period':'2026-10-10','value':1.7},
            {'period':'2026-11-10','value':1.6},
        ]
        inflation=[
            {'period':'2026-08','published':'2026-09-10','value':0.8},
            {'period':'2026-09','published':'2026-10-10','value':1.0},
            {'period':'2026-10','published':'2026-11-10','value':1.2},
        ]
        estimate=china_real_rate_proxy(yields,inflation)
        self.assertEqual(estimate['value'],0.4)
        self.assertEqual(estimate['at_cpi_release'],0.4)
        self.assertEqual(estimate['previous_release_proxy'],0.7)
        self.assertEqual(estimate['change_since_previous_release'],-0.3)

    def test_china_real_rate_proxy_requires_release_timestamps(self):
        from api.engine import china_real_rate_proxy
        self.assertIsNone(china_real_rate_proxy(
            [{'period':'2026-11-10','value':1.6}],
            [{'period':'2026-10','value':1.2}],
        ))

    def test_summary_direction_marks_follow_the_main_conclusion(self):
        from api.engine import summary_directions
        summary='各股市方向判断以偏弱为主，虽有近期指数反弹，但单日变动不足以确认反转。'
        marks=summary_directions(summary,[{'quote':'偏弱为主','direction':'down'}])
        self.assertEqual(marks,[{'quote':'偏弱为主','direction':'down','start':8,'end':12}])
        self.assertEqual(summary_directions(summary,[{'quote':'黄金走强','direction':'up'}]),[])

    def test_atlanta_fed_mpt_parser_returns_hike_and_cut_history(self):
        from unittest.mock import patch
        from api import feeds
        class Response:
            text='''var contract1_startDate = ["2026-12-16"];
            var contract1_ProbsCut = [["2026-11-27",1.4],["2026-11-26",1.2]];
            var contract1_ProbsHike = [["2026-11-27",96.9],["2026-11-26",97.4]];'''
        with patch.object(feeds,'get',return_value=Response()):
            rows,_=feeds.fed_probabilities()
        values={(key,period):(value,published) for key,period,value,url,amount,published in rows}
        self.assertEqual(values[('fed_hike_prob','2026-11-27')],(96.9,'2026-12-16'))
        self.assertEqual(values[('fed_cut_prob','2026-11-26')],(1.2,'2026-12-16'))

    def test_ai_receives_policy_probability_and_same_meeting_change(self):
        import json,os
        from types import SimpleNamespace
        from unittest.mock import patch
        from api.engine import model_call
        snapshot={'version':RULE_VERSION,'events':[],'sectors':[{
            'id':'rates','name':'美国利率','focus':'以实际利率判断。',
            'frames':{'short':{'direction':'实际利率下行'},'swing':{'direction':'实际利率下行'}},
            'evidence':{
                'real10':{'id':39,'name':'美国 10 年期实际利率','source':'美国财政部','value':1.8,'unit':'%','period':'2026-11-27','freq':'日度','previous':1.85,'previous_period':'2026-11-26','amount':None},
                'fed_hike_prob':{'id':40,'name':'美联储会议加息概率','source':'亚特兰大联储 MPT','value':96.9,'unit':'%','period':'2026-11-27','freq':'日度','previous':97.4,'previous_period':'2026-11-26','published':'2026-12-16','amount':None},
            }}]}
        answer={'market_summary':'美国 10 年期实际利率回落至 1.8%；12 月 16 日加息概率为 96.9%，较前次下降 0.5 个百分点。','sectors':[{'id':'rates','thesis':'实际利率回落。','counter':'单日变化不代表趋势。','action':'等待下一组数据确认。','refs':[40]}]}
        response=SimpleNamespace(ok=True,is_redirect=False,raise_for_status=lambda:None,json=lambda:{'choices':[{'message':{'content':json.dumps(answer,ensure_ascii=False)}}]})
        config={'FINBOARD_AI_BASE_URL':'https://model.example/v1','FINBOARD_AI_MODEL':'test','FINBOARD_AI_API_KEY':'test-key'}
        with patch.dict(os.environ,config),patch('api.engine.requests.post',return_value=response) as request:
            model_call(snapshot)
        sent=json.loads(request.call_args.kwargs['json']['messages'][1]['content'])
        self.assertEqual(sent['us_policy_expectations'][0],{'type':'加息','meeting_date':'2026-12-16','as_of':'2026-11-27','probability_pct':96.9,'previous_pct':97.4,'previous_as_of':'2026-11-26'})
        self.assertIn('也不写中国实际利率',request.call_args.kwargs['json']['messages'][0]['content'])

    def test_requires_two_confirming_observations(self):
        points = self.values([100] * 21 + [101, 102])
        first = calculate(points[:-1], 20)
        second = calculate(points, 20)
        self.assertEqual((first['side'], first['up']), (0, 1))
        self.assertEqual((second['side'], second['up']), (1, 2))

    def test_two_inside_observations_clear_established_direction(self):
        points = self.values([100] * 21 + [101, 102, 100, 100])
        before = calculate(points[:-2], 20)
        once_inside = calculate(points[:-1], 20)
        twice_inside = calculate(points, 20)
        self.assertEqual(before['side'], 1)
        self.assertEqual((once_inside['side'], once_inside['inside']), (1, 1))
        self.assertEqual((twice_inside['side'], twice_inside['up'], twice_inside['down'], twice_inside['inside']), (0, 0, 0, 2))

    def test_yields_use_basis_points_and_keep_native_direction(self):
        points = self.values([4.0] * 21 + [4.08, 4.12])
        state = calculate(points, 20, basis='yield')
        self.assertEqual(state['side'], 1)
        self.assertAlmostEqual(threshold(20, 4, 'yield'), .025)
        self.assertEqual(threshold(60, 4, 'yield'), .05)

    def test_inverse_fx_exposes_direction_for_currency_label(self):
        points = self.values([7.0] * 21 + [6.95, 6.94])
        self.assertEqual(calculate(points, 20, basis='inverse')['side'], -1)

    def test_price_series_requires_sufficient_history(self):
        self.assertIsNone(calculate(self.values([100] * 20), 20))

    def test_live_quote_replaces_same_day_daily_bar_and_can_append_current_day(self):
        from api.engine import merge_live_bar
        history=[{'id':i,'period':f'2026-11-{i+1:02d}','value':100.0,'amount':1_000_000} for i in range(1,22)]
        updated,live=merge_live_bar(history,{'period':'2026-11-23','value':103.0,'amount':2_000_000,'source':'feed'})
        self.assertEqual(len(updated),len(history)+1)
        self.assertEqual(updated[-1]['value'],103.0)
        self.assertTrue(live['live'])
        same,live=merge_live_bar(updated,{'period':'2026-11-23','value':104.0,'amount':None})
        self.assertEqual(len(same),len(updated))
        self.assertEqual((same[-1]['value'],same[-1]['amount']),(104.0,None))
        state=calculate(same,20,volume=True)
        self.assertIsNone(state['volume_ok'])
        self.assertEqual(state['side'],0)  # one intraday close is not two-period confirmation
        confirmed,_=merge_live_bar(same,{'period':'2026-11-24','value':105.0,'amount':None})
        self.assertEqual(calculate(confirmed,20,volume=True)['side'],1)

    def test_market_groups_put_stock_markets_first_and_macro_last(self):
        from api.catalog import MARKET_GROUP_ORDER, SERIES
        groups=set(item.group for item in SERIES.values())
        self.assertTrue({'美国股市','中国股市','全球股市','利率','贵金属','外汇','能源','加密货币','宏观'}<=groups)
        ranks=[MARKET_GROUP_ORDER.index(group) for group in MARKET_GROUP_ORDER if group in groups]
        self.assertEqual(ranks,sorted(ranks))
        self.assertLess(ranks.index(MARKET_GROUP_ORDER.index('全球股市')),ranks.index(MARKET_GROUP_ORDER.index('利率')))
        self.assertEqual(MARKET_GROUP_ORDER[ranks[-1]],'宏观')
        self.assertEqual(SERIES['kospi'].source,'Yahoo Finance · 指数')
        self.assertEqual(SERIES['silver'].group,'贵金属')
        self.assertEqual({SERIES[key].group for key in ('hkfund','hktech','hsi')},{'中国股市'})
        self.assertEqual({SERIES[key].group for key in ('jp','EWJ','eu','VGK','kospi','taiwan')},{'全球股市'})

    def test_event_title_translation_requires_complete_chinese_results(self):
        import json,os
        from types import SimpleNamespace
        from unittest.mock import patch
        from api.engine import translate_event_titles

        items=[{'id':3,'title':'Federal Reserve meeting'}, {'id':4,'title':'CPI release'}]
        answer={'items':[{'id':3,'title_zh':'美联储会议'},{'id':4,'title_zh':'消费者价格指数发布'}]}
        response=SimpleNamespace(raise_for_status=lambda:None,json=lambda:{'choices':[{'message':{'content':json.dumps(answer,ensure_ascii=False)}}]})
        config={'FINBOARD_AI_BASE_URL':'https://model.example/v1','FINBOARD_AI_MODEL':'test','FINBOARD_AI_API_KEY':'test-key'}
        with patch.dict(os.environ,config),patch('api.engine.requests.post',return_value=response):
            self.assertEqual(translate_event_titles(items),{3:'美联储会议',4:'消费者价格指数发布'})
        answer['items'].pop()
        with patch.dict(os.environ,config),patch('api.engine.requests.post',return_value=response):
            with self.assertRaises(ValueError):translate_event_titles(items)

    def test_event_translation_batches_large_backlog(self):
        import json,os
        from types import SimpleNamespace
        from unittest.mock import patch
        from api.engine import translate_event_titles

        items=[{'id':i,'title':f'Headline {i}'} for i in range(1,26)]
        config={'FINBOARD_AI_BASE_URL':'https://model.example/v1','FINBOARD_AI_MODEL':'test','FINBOARD_AI_API_KEY':'test-key'}
        def translated_response(*args,**kwargs):
            request=json.loads(kwargs['json']['messages'][1]['content'])
            answer={'items':[{'id':item['id'],'title_en':f'English headline {item["id"]}'} for item in request]}
            return SimpleNamespace(raise_for_status=lambda:None,json=lambda:{'choices':[{'message':{'content':json.dumps(answer)}}]})
        with patch.dict(os.environ,config),patch('api.engine.requests.post',side_effect=translated_response) as post:
            result=translate_event_titles(items,'en')
        self.assertEqual(len(result),25)
        self.assertEqual(post.call_count,2)
        self.assertLessEqual(max(len(json.loads(call.kwargs['json']['messages'][1]['content'])) for call in post.call_args_list),20)

    def test_event_translation_keeps_valid_titles_when_other_rows_fail(self):
        import json
        from unittest.mock import Mock, patch
        from api.engine import translate_event_titles

        items = [{'id': ident, 'title': '原文'} for ident in range(1, 6)]
        answer = {'items': [
            {'id': 1, 'title_en': 'English headline'},
            {'id': 2, 'title_en': None},
            {'id': 3, 'title_en': 'Headline for three'},
            {'id': 3, 'title_en': 'Conflicting headline for three'},
            {'id': 4, 'title_en': '中文标题'},
        ]}
        response = Mock()
        response.json.return_value = {'choices': [{'message': {'content': json.dumps(answer)}}]}
        connection = {'base_url': 'https://model.example/v1', 'model': 'test', 'api_key': 'test-key'}
        issues = []
        with patch('api.engine.runtime.model', return_value=connection), patch('api.engine.requests.post', return_value=response):
            result = translate_event_titles(items, 'en', issues=issues)
        self.assertEqual(result, {1: 'English headline'})
        self.assertEqual(issues, ['id 2: missing or empty title_en', 'id 3: duplicate id', 'id 4: wrong target language', 'missing IDs 5'])

    def test_translation_stops_after_two_consecutive_non_json_replies(self):
        from unittest.mock import Mock, patch
        from api.engine import translate_event_titles
        from api.model_usage import counters

        items = [{'id': ident, 'title': 'Original'} for ident in range(1, 81)]
        response = Mock()
        response.json.return_value = {'choices': [{'finish_reason':'stop', 'message': {'content':'I cannot answer this.'}}]}
        connection = {'base_url':'https://model.example/v1', 'model':'test', 'api_key':'test-key'}
        issues, usage = [], counters()
        with patch('api.engine.runtime.model', return_value=connection), patch('api.engine.requests.post', return_value=response) as post:
            self.assertEqual(translate_event_titles(items, 'zh', issues=issues, usage=usage), {})
        self.assertEqual(post.call_count, 2)
        self.assertEqual(usage['requests'], 2)
        self.assertIn('model returned non-JSON text', issues[0])
        self.assertIn('remaining batches deferred', issues[-1])

    def test_english_translation_accepts_generic_title_only_for_valid_target_text(self):
        import json
        from unittest.mock import Mock, patch
        from api.engine import translate_event_titles

        items = [{'id': ident, 'title': '原文'} for ident in range(1, 6)]
        answer = {'items': [
            {'id': 1, 'title': 'A translated headline'},
            {'id': 2, 'title': '原文'},
            {'id': 3, 'title': 'Ignored alias', 'title_en': 'Preferred headline'},
            {'id': 4, 'title': 'First headline'},
            {'id': 4, 'title': 'Conflicting headline'},
            {'id': 5, 'title': '   '},
        ]}
        response = Mock()
        response.json.return_value = {'choices': [{'message': {'content': json.dumps(answer)}}]}
        connection = {'base_url': 'https://model.example/v1', 'model': 'test', 'api_key': 'test-key'}
        issues = []
        with patch('api.engine.runtime.model', return_value=connection), patch('api.engine.requests.post', return_value=response) as post:
            result = translate_event_titles(items, 'en', issues=issues)
        self.assertEqual(result, {1: 'A translated headline', 3: 'Preferred headline'})
        self.assertEqual(issues, ['id 2: wrong target language', 'id 4: duplicate id', 'id 5: missing or empty title_en'])
        post.assert_called_once()

    def test_event_translation_fits_overlong_valid_title_without_requeueing(self):
        import json
        from unittest.mock import Mock, patch
        from api.engine import translate_event_titles

        items = [{'id': ident, 'title': '原文'} for ident in (7015, 7016, 7017)]
        english_prefix = 'Financial news headline ' * 9
        chinese_title = '财经新闻标题' * 45
        for lang, long_title, expected in (
            ('en', english_prefix + 'University representatives announced the event', english_prefix + 'University…'),
            ('zh', chinese_title, chinese_title[:239] + '…'),
        ):
            with self.subTest(lang=lang):
                field = f'title_{lang}'
                boundary_title = ('a' if lang == 'en' else '财') * 240
                wrong_title = 'a' * 250 + ('中' if lang == 'en' else '')
                answer = {'items': [
                    {'id': 7015, field: long_title},
                    {'id': 7016, field: boundary_title},
                    {'id': 7017, field: wrong_title},
                ]}
                response = Mock()
                response.json.return_value = {'choices': [{'message': {'content': json.dumps(answer)}}]}
                connection = {'base_url': 'https://model.example/v1', 'model': 'test', 'api_key': 'test-key'}
                issues = []
                with patch('api.engine.runtime.model', return_value=connection), patch('api.engine.requests.post', return_value=response) as post:
                    titles = translate_event_titles(items, lang, issues=issues)
                self.assertEqual(titles, {7015: expected, 7016: boundary_title})
                self.assertLessEqual(len(titles[7015]), 240)
                self.assertEqual(issues, ['id 7017: wrong target language'])
                post.assert_called_once()

    def test_volume_confirmation_requires_observed_turnover(self):
        points = self.values([100] * 21 + [101, 102])
        points[-1]['amount'] = 0
        state = calculate(points, 20, volume=True)
        self.assertEqual((state['side'], state['volume_ok']), (0, False))
        points[-1]['amount'] = 2_000_000_000
        state = calculate(points, 20, volume=True)
        self.assertEqual((state['side'], state['volume_ok']), (1, True))

    def test_signature_ignores_small_intraday_noise(self):
        base = {'version': RULE_VERSION, 'events': [], 'sectors': [{
            'id': 'crypto', 'primary': 'btc', 'point': {'id': 1},
            'frames': {'short': {'side': 1}, 'swing': {'side': 1}},
            'evidence': {'btc_5m': {'value': 100, 'previous': 100, 'id': 1}},
        }]}
        small = {'version': RULE_VERSION, 'events': [], 'sectors': [{
            **base['sectors'][0], 'evidence': {'btc_5m': {'value': 100.5, 'previous': 100, 'id': 2}},
        }]}
        large = {'version': RULE_VERSION, 'events': [], 'sectors': [{
            **base['sectors'][0], 'evidence': {'btc_5m': {'value': 102, 'previous': 100, 'id': 3}},
        }]}
        self.assertEqual(effective_signature(base), effective_signature(small))
        self.assertNotEqual(effective_signature(base), effective_signature(large))

    def test_bls_year_over_year_uses_same_month_last_year(self):
        from unittest.mock import patch
        from api import feeds

        values = {
            'CUSR0000SA0': [('2025', 'M10', '200'), ('2026', 'M09', '200'), ('2026', 'M10', '210')],
            'CUSR0000SA0L1E': [('2025', 'M10', '300'), ('2026', 'M09', '305'), ('2026', 'M10', '306')],
            'CUUR0000SA0': [('2025', 'M10', '200'), ('2026', 'M10', '210')],
            'CUUR0000SA0L1E': [('2025', 'M10', '300'), ('2026', 'M10', '306')],
            'CES0000000001': [('2026', 'M09', '1000'), ('2026', 'M10', '1002')],
            'LNS14000000': [('2026', 'M10', '4.1')],
            'CES0500000003': [('2026', 'M09', '37.5'), ('2026', 'M10', '37.65')],
        }

        class Response:
            def raise_for_status(self):
                pass
            def json(self):
                return {'status': 'REQUEST_SUCCEEDED', 'Results': {'series': [{'seriesID': code, 'data': [{'year': y, 'period': p, 'value': value} for y, p, value in data]} for code, data in values.items()]}}

        with patch.object(feeds.requests, 'post', side_effect=lambda url, **kw: Response()):
            rows, _ = feeds.bls()
        derived = {(key, period): value for key, period, value, *_ in rows}
        self.assertAlmostEqual(derived[('uscpi_yoy', '2026-10')], 5.0)
        self.assertAlmostEqual(derived[('uscore_yoy', '2026-10')], 2.0)
        self.assertAlmostEqual(derived[('uscpi_mom', '2026-10')], 5.0)
        self.assertEqual(derived[('jobs_delta', '2026-10')], 2.0)
        self.assertEqual(derived[('wages_mom', '2026-10')], .4)
        self.assertEqual(derived[('uscore_mom', '2026-10')], .3279)

    def test_news_titles_are_parsed_as_data_with_source_attribution(self):
        from unittest.mock import patch
        from api import feeds

        class Response:
            content = b'''<rss><channel><item><title>Policy headline</title>
            <link>https://news.example/story?id=1</link>
            <pubDate>Sat, 28 Nov 2026 04:00:00 GMT</pubDate>
            <source>Example News</source></item></channel></rss>'''

        with patch.object(feeds, 'get', side_effect=lambda *args, **kwargs: Response()):
            rows, items = feeds.google_news()
        self.assertEqual(rows, [])
        self.assertEqual(len(items), 4)
        self.assertEqual(items[0][2], 'Example News')
        self.assertEqual(items[0][4:6], ('media', '美国与全球市场'))
        self.assertEqual(sum(item[5]=='AI 与科技产业' for item in items),2)

    def test_bond_feeds(self):
        import datetime as dt
        from unittest.mock import Mock, patch
        from api import feeds
        from api.catalog import SERIES
        today=dt.datetime.now(feeds.NY).date()
        response=Mock(text=f'Date,2 Yr,10 Yr\n{today:%m/%d/%Y},4.70,4.45\n')
        with patch.object(feeds,'get',return_value=response):
            rows,_=feeds.treasury(False)
        self.assertEqual({r[:3] for r in rows if r[0]=='us10_2'},{('us10_2',str(today),-25)})
        response=Mock(url='https://data-api.ecb.europa.eu/',text='TIME_PERIOD,OBS_VALUE\n'+
                      '\n'.join(f'{today-dt.timedelta(days=i)},3.25' for i in range(60)))
        with patch.object(feeds,'get',return_value=response):
            rows,_=feeds.ecb_bond_yield()
        self.assertEqual(len(rows),60)
        self.assertEqual(rows[0][:3],('ea_aaa10',str(today),3.25))
        self.assertEqual({SERIES[key].group for key in ('us10_2','ea_aaa10','hy_oas')},{'利率'})

    def test_fred_collects_nasdaq_ai_and_robotics_indices(self):
        from unittest.mock import patch
        from api import feeds

        class Response:
            text='DATE,VALUE\n2026-11-26,100\n2026-11-27,101\n'
        with patch.object(feeds,'get',return_value=Response()) as request:
            rows,_=feeds.fred()
        self.assertEqual({row[0] for row in rows},{'dollar','hy_oas','nqintel','nqrobo'})
        self.assertEqual(request.call_count,4)
        self.assertIn('NASDAQNQINTEL',[call.kwargs['params']['id'] for call in request.call_args_list])
        self.assertIn('NASDAQNQROBO',[call.kwargs['params']['id'] for call in request.call_args_list])

    def test_sec_and_boj_feeds_collect_relevant_official_announcements(self):
        from unittest.mock import patch
        from api import feeds

        class Response:
            content = b'''<rss><channel><item><title>Financial market policy update</title>
            <link>https://official.example/update</link>
            <pubDate>Sat, 28 Nov 2026 04:00:00 GMT</pubDate></item></channel></rss>'''

        with patch.object(feeds, 'get', return_value=Response()):
            _, sec_items = feeds.sec_news()
            _, boj_items = feeds.boj_news()
        self.assertEqual(sec_items[0][2:6], ('美国证券交易委员会','https://official.example/update','official','美国市场监管'))
        self.assertEqual(boj_items[0][2:6], ('日本银行','https://official.example/update','official','日本政策与经济'))

    def test_calendar_merge_deduplicates_same_release_across_sources_not_gdp_stages(self):
        from api.engine import merge_calendar_events
        items=[
            {'kind':'calendar','title':'Consumer Price Index','period_label':'October 2026','stamp':'2026-11-12T13:30:00+00:00','source':'BLS','url':'https://bls.gov/a'},
            {'kind':'calendar','title':'CPI · October 2026','period_label':'October 2026','stamp':'2026-11-12T13:30:00+00:00','source':'XOOMAR · BLS','url':'https://xoomar.com/a'},
            {'kind':'calendar','title':'Advance Estimate Gross Domestic Product','period_label':'Q3 2026','stamp':'2026-10-30T12:30:00+00:00','source':'BEA','url':'https://bea.gov/a'},
            {'kind':'calendar','title':'Second Estimate Gross Domestic Product','period_label':'Q3 2026','stamp':'2026-11-25T13:30:00+00:00','source':'BEA','url':'https://bea.gov/b'},
        ]
        merged=merge_calendar_events(items)
        self.assertEqual(len(merged),3)
        cpi=next(item for item in merged if 'Consumer' in item['title'])
        self.assertEqual(set(cpi['sources']),{'BLS','XOOMAR · BLS'})

    def test_ai_must_return_complete_output_with_known_evidence_references(self):
        import json
        import os
        from types import SimpleNamespace
        from unittest.mock import patch
        from api.engine import model_call

        snapshot = {'version': RULE_VERSION, 'events': [], 'sectors': [{
            'id': 'us', 'name': '美国股市', 'focus': '检查就业和利率。',
            'frames': {'short': {'direction': '偏强'}, 'swing': {'direction': '震荡'}},
            'evidence': {'jobs_delta': {'id': 23, 'name': '非农月增', 'source': 'BLS', 'value': 90, 'unit': '千人', 'period': '2026-10', 'freq': '月度', 'previous': 120, 'previous_period': '2026-09', 'amount': None}},
        }]}
        answer = {'market_summary': '各股市方向判断以偏弱为主，虽有近期指数反弹，但单日变动不足以确认反转。', 'market_summary_directions': [{'quote': '偏弱为主', 'direction': 'down'}], 'sectors': [{'id': 'us', 'thesis': '就业增速较前月放缓。', 'counter': '单月数据尚未形成持续趋势。', 'action': '等待下一次就业数据验证。', 'refs': [23]}]}
        result = SimpleNamespace(ok=True, is_redirect=False, raise_for_status=lambda: None,
                                 json=lambda: {'choices': [{'message': {'content': json.dumps(answer, ensure_ascii=False)}}]})
        config = {'FINBOARD_AI_BASE_URL': 'https://model.example/v1', 'FINBOARD_AI_MODEL': 'test-model', 'FINBOARD_AI_API_KEY': 'private-test-key'}
        with patch.dict(os.environ, config), patch('api.engine.requests.post', return_value=result) as request:
            output = model_call(snapshot)
            self.assertEqual(output['us']['refs'], [23])
            self.assertEqual(output['market_summary'], answer['market_summary'])
            self.assertEqual(output['market_summary_directions'][0]['quote'], '偏弱为主')
            self.assertEqual(output['market_summary_directions'][0]['direction'], 'down')
            sent = json.loads(request.call_args.kwargs['json']['messages'][1]['content'])
            self.assertEqual(sent['evidence_by_id']['23']['previous'], 120)
            self.assertEqual(sent['sectors'][0]['allowed_refs'], [23])
            self.assertIn('499',request.call_args.kwargs['json']['messages'][0]['content'])
            answer['market_summary'] = '震' * 498 + '。'
            self.assertEqual(model_call(snapshot)['market_summary'], answer['market_summary'])
            first_sentence='市场仍待确认。'
            answer['market_summary'] = first_sentence + '震' * 500 + '。'
            request.reset_mock()
            self.assertEqual(model_call(snapshot)['market_summary'],first_sentence)
            self.assertEqual(request.call_count,2)
            self.assertIn('上次 market_summary',request.call_args.kwargs['json']['messages'][0]['content'])
            answer['market_summary'] = '市场仍待确认。'
        answer['sectors'][0]['refs'] = [999]
        with patch.dict(os.environ, config), patch('api.engine.requests.post', return_value=result):
            with self.assertRaisesRegex(ValueError, r'model references invalid for us:.*999.*23'):
                model_call(snapshot)
        answer['sectors'][0]['refs'] = [23]
        answer['market_summary'] = ''
        with patch.dict(os.environ, config), patch('api.engine.requests.post', return_value=result):
            with self.assertRaises(ValueError):
                model_call(snapshot)

    def test_english_summary_budget_includes_rates_and_preserves_annotations(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import patch
        from api import engine, runtime

        row={'id': 23, 'name':'Real yield', 'value':1.8, 'previous':1.85,
             'previous_period':'2026-11-27', 'period':'2026-11-30'}
        snap={'version':RULE_VERSION,'lang':'en','events':[], 'sectors':[
            {'id':'rates','name':'Rates','frames':{},'evidence':{'real10':row}},
        ]}
        prefix=engine.policy_market_summary(snap,'')
        budget=runtime.EN_MARKET_SUMMARY_LIMIT-len(prefix)
        opening='Equities remain under pressure.'
        answer={'market_summary':opening+' '+('x'*(budget-len(opening)-2))+'.',
                'market_summary_directions':[{'quote':'under pressure','direction':'down'}],
                'sectors':[{'id':'rates','thesis':'Real yields edged lower.','counter':'One reading is not a trend.',
                            'action':'Watch the next release.','refs':[23]}]}
        def respond(*args,**kwargs):
            return SimpleNamespace(ok=True,is_redirect=False,raise_for_status=lambda:None,
                json=lambda:{'choices':[{'message':{'content':json.dumps(answer)}}]})
        with patch('api.engine.runtime.read',return_value={}), patch('api.engine.runtime.model',return_value={
                'base_url':'https://model.example/v1','model':'test-model','api_key':'test'}), \
                patch('api.engine.requests.post',side_effect=respond) as request:
            output=engine.model_call(snap)
            self.assertEqual(request.call_count,1)
            self.assertEqual(len(output['market_summary']),1000)
            prompt=request.call_args.kwargs['json']['messages'][0]['content']
            self.assertIn('1000 characters including',prompt)
            self.assertIn(f'maximum {budget} characters',prompt)
            request.reset_mock()
            answer['market_summary']='U.S. equities remain under pressure. '+('x'*1000)+'.'
            output=engine.model_call(snap)
            self.assertEqual(request.call_count,2)
            self.assertIn('Your previous market_summary',request.call_args.kwargs['json']['messages'][0]['content'])
            self.assertEqual(output['market_summary'], prefix + 'U.S. equities remain under pressure.')
            mark,=output['market_summary_directions']
            self.assertEqual(output['market_summary'][mark['start']:mark['end']], 'under pressure')
            self.assertEqual(output['rates']['refs'],[23])

    def test_ai_retries_once_with_allowed_reference_ids(self):
        import json
        import os
        from types import SimpleNamespace
        from unittest.mock import patch
        from api.engine import model_call

        snapshot = {'version': RULE_VERSION, 'events': [], 'sectors': [{
            'id': 'us', 'name': 'US stocks', 'focus': 'Watch employment.',
            'frames': {'short': {'direction': 'range'}, 'swing': {'direction': 'range'}},
            'evidence': {'jobs': {'id': 23, 'name': 'Jobs', 'source': 'BLS', 'value': 90}},
        }]}
        invalid = {'market_summary': 'Waiting for jobs data.', 'sectors': [{
            'id': 'us', 'thesis': 'Jobs softened.', 'counter': 'One month is insufficient.',
            'action': 'Wait for more data.', 'refs': [999],
        }]}
        valid = dict(invalid)
        valid['sectors'] = [dict(invalid['sectors'][0], refs=[23])]
        def response(payload):
            return SimpleNamespace(ok=True, is_redirect=False, raise_for_status=lambda: None,
                json=lambda: {'choices': [{'message': {'content': json.dumps(payload)}}]})
        config = {'FINBOARD_AI_BASE_URL': 'https://model.example/v1', 'FINBOARD_AI_MODEL': 'test-model', 'FINBOARD_AI_API_KEY': 'private-test-key'}
        with patch.dict(os.environ, config), patch('api.engine.requests.post', side_effect=[response(invalid), response(valid)]) as request:
            output = model_call(snapshot)
        self.assertEqual(output['us']['refs'], [23])
        self.assertEqual(request.call_count, 2)
        retry_prompt = request.call_args_list[1].kwargs['json']['messages'][0]['content']
        self.assertIn('available=[23]', retry_prompt)
        self.assertIn('JSON 整数数组', retry_prompt)

    def test_ai_discards_unsupported_ids_when_valid_evidence_references_remain(self):
        import json
        import os
        from types import SimpleNamespace
        from unittest.mock import patch
        from api.engine import model_call

        snapshot = {'version': RULE_VERSION, 'lang': 'en', 'events': [], 'sectors': [{
            'id': 'us', 'name': 'US equities', 'focus': 'Assess the supplied evidence.',
            'frames': {'short': {'direction': 'range'}, 'swing': {'direction': 'range'}},
            'evidence': {'jobs': {'id': 23, 'name': 'Jobs', 'source': 'BLS', 'value': 90}},
        }]}
        answer = {'market_summary': 'US equities remain range-bound pending fresh data.', 'sectors': [{
            'id': 'us', 'thesis': 'Employment growth moderated.', 'counter': 'One report is not a trend.',
            'action': 'Wait for another release.', 'refs': [23, 1024],
        }]}
        response = SimpleNamespace(ok=True, is_redirect=False, raise_for_status=lambda: None,
            json=lambda: {'choices': [{'message': {'content': json.dumps(answer)}}]})
        config = {'FINBOARD_AI_BASE_URL': 'https://model.example/v1', 'FINBOARD_AI_MODEL': 'test-model', 'FINBOARD_AI_API_KEY': 'private-test-key'}
        with patch.dict(os.environ, config), patch('api.engine.requests.post', return_value=response) as request:
            with self.assertLogs('finboard', level='WARNING'):
                output = model_call(snapshot)
        self.assertEqual(output['us']['refs'], [23])
        self.assertEqual(request.call_count, 1)
        sent = json.loads(request.call_args.kwargs['json']['messages'][1]['content'])
        self.assertEqual(sent['sectors'][0]['allowed_refs'], [23])
        system = request.call_args.kwargs['json']['messages'][0]['content']
        self.assertIn('same sector item’s allowed_refs array', system)

    def test_english_sector_fields_accept_complete_sentences_and_report_overflow(self):
        import json
        from unittest.mock import Mock, patch
        from api.engine import SectorTextError, model_call

        snapshot = {'version': RULE_VERSION, 'lang': 'en', 'events': [], 'sectors': [{
            'id': 'cn', 'name': 'China equities', 'focus': 'Assess the supplied evidence.',
            'frames': {'short': {'direction': 'range'}, 'swing': {'direction': 'range'}},
            'evidence': {},
        }]}
        sentence = ('Wait for the CSI 300 to regain its previous close and for the Hang Seng Tech Index '
                    'to strengthen before adding equity exposure.')
        field = {'id': 'cn', 'thesis': 'CSI 300 is range-bound.', 'counter': 'Breadth is mixed.',
                 'action': sentence, 'refs': []}
        answer = {'market_summary': 'Equities await confirmation.', 'sectors': [field]}
        response = Mock(ok=True, is_redirect=False)
        response.json.side_effect = lambda: {'choices': [{'message': {'content': json.dumps(answer)}}]}
        config = {'enabled': True, 'base_url': 'https://model.example/v1', 'api_key': 'mock', 'model': 'mock'}
        with patch('api.engine.runtime.read', return_value={}), patch('api.engine.runtime.model', return_value=config), \
             patch('api.engine.requests.post', return_value=response) as request:
            self.assertGreater(len(sentence), 95)
            self.assertEqual(model_call(snapshot)['cn']['action'], sentence)
            field['action'] = 'a' * 241
            with self.assertRaisesRegex(SectorTextError, r'cn\.action: 241 characters, limit 240') as error:
                model_call(snapshot)
            field['action'] = sentence
            model_call(snapshot, _sector_text_error=str(error.exception))
            prompt = request.call_args.kwargs['json']['messages'][0]['content']
            self.assertIn('cn.action: 241 characters', prompt)
            field['action'] = None
            with self.assertRaisesRegex(SectorTextError, r'cn\.action: missing or empty string'):
                model_call(snapshot)

    def test_ai_accepts_more_than_twelve_valid_market_evidence_references(self):
        import json
        import os
        from types import SimpleNamespace
        from unittest.mock import patch
        from api.engine import model_call

        evidence = {f'item_{i}': {'id': i, 'name': f'Indicator {i}', 'source': 'test', 'value': i} for i in range(1, 15)}
        snapshot = {'version': RULE_VERSION, 'lang': 'en', 'events': [], 'sectors': [{
            'id': 'rates', 'name': 'US interest rates', 'focus': 'Assess rates.',
            'frames': {'short': {'direction': 'range'}, 'swing': {'direction': 'range'}},
            'evidence': evidence,
        }]}
        answer = {'market_summary': 'Rates await further evidence.', 'sectors': [{
            'id': 'rates', 'thesis': 'Multiple indicators are available.', 'counter': 'Signals may conflict.',
            'action': 'Reassess after new releases.', 'refs': list(range(1, 15)),
        }]}
        response = SimpleNamespace(ok=True, is_redirect=False, raise_for_status=lambda: None,
            json=lambda: {'choices': [{'message': {'content': json.dumps(answer)}}]})
        config = {'FINBOARD_AI_BASE_URL': 'https://model.example/v1', 'FINBOARD_AI_MODEL': 'test-model', 'FINBOARD_AI_API_KEY': 'private-test-key'}
        with patch.dict(os.environ, config), patch('api.engine.requests.post', return_value=response):
            output = model_call(snapshot)
        self.assertEqual(output['rates']['refs'], list(range(1, 15)))

    def test_nbs_calendar_keeps_monthly_releases_distinct_and_uses_official_times(self):
        import datetime as dt
        from api import feeds

        headers = '<tr>' + ''.join(f'<th>{x}</th>' for x in ['序号', '内容'] + [f'{m}月' for m in range(1, 13)]) + '</tr>'
        values = [''] * 12
        values[10], values[11] = '30/一', '9/三'
        data = '<tr>' + ''.join(f'<td>{x}</td>' for x in ['1', '居民消费价格指数月度报告'] + values) + '</tr>'
        times = '<tr><td>9:30</td><td>9:30</td></tr>'
        html = f'<h1>2026年国家统计局主要统计信息发布日程表</h1><table>{headers}{data}{times}</table>'

        items = feeds.parse_nbs_calendar(html, dt.date(2026, 11, 28))
        self.assertEqual([x[1] for x in items], ['2026-11-30T09:30:00+08:00', '2026-12-09T09:30:00+08:00'])
        self.assertEqual(len({x[0] for x in items}), 2)
        self.assertTrue(all(x[2] == '国家统计局' and x[4] == 'calendar' for x in items))

    def test_xoomar_calendar_keeps_periods_and_filters_low_impact_and_invalid_links(self):
        import datetime as dt
        from api import feeds

        payload={'data':[
            {'source':'bls','eventName':'Employment Situation','importance':'high','scheduledAt':'2026-12-04T13:30:00.000Z','periodLabel':'November 2026','canonicalUrl':'https://xoomar.com/markets/calendar/jobs-report'},
            {'source':'dol','eventName':'Initial Jobless Claims','importance':'med','scheduledAt':'2026-12-03T13:30:00.000Z','periodLabel':'Week ending 2026-11-28','canonicalUrl':'https://xoomar.com/markets/calendar/jobless-claims'},
            {'source':'fed','eventName':'FOMC Rate Decision','importance':'low','scheduledAt':'2026-12-09T19:00:00.000Z','canonicalUrl':'https://xoomar.com/markets/calendar/fomc'},
            {'source':'bea','eventName':'PCE','importance':'high','scheduledAt':'2026-12-04T13:30:00.000Z','canonicalUrl':'https://example.com/event'},
            {'source':'bea','eventName':'Past release','importance':'high','scheduledAt':'2026-11-27T13:30:00.000Z','canonicalUrl':'https://xoomar.com/markets/calendar/pce'},
        ]}
        events=feeds.parse_xoomar_calendar(payload,dt.date(2026,11,28))
        self.assertEqual(len(events),2)
        self.assertEqual(events[0][0],'Employment Situation · November 2026')
        self.assertEqual(events[0][2:6],('XOOMAR · BLS','https://xoomar.com/markets/calendar/jobs-report','calendar','美国数据'))
        self.assertEqual(events[1][0],'Initial Jobless Claims · Week ending 2026-11-28')
        self.assertEqual(events[1][5],'美国数据')

    def test_xoomar_calendar_uses_server_api_key_header(self):
        import os
        from types import SimpleNamespace
        from unittest.mock import patch
        from api import feeds

        payload={'data':[{'source':'fed','eventName':'FOMC Rate Decision','importance':'high','scheduledAt':'2026-12-09T19:00:00Z','canonicalUrl':'https://xoomar.com/markets/calendar/fomc'}]}
        response=SimpleNamespace(json=lambda:payload)
        with patch.dict(os.environ,{'XOOMAR_API_KEY':'test-secret'}),patch.object(feeds,'get',return_value=response) as request:
            rows,events=feeds.xoomar_calendar()
        self.assertEqual(rows,[])
        self.assertEqual(request.call_args.args[0],feeds.XOOMAR_CALENDAR)
        self.assertEqual(request.call_args.kwargs['headers'],{'X-API-Key':'test-secret'})
        self.assertEqual(events[0][5],'美国政策')

    def test_ecb_calendar_keeps_all_day_dates_and_press_conference_label(self):
        import datetime as dt
        from api import feeds

        html = '''<main id="main-content"><div class="definition-list"><dl>
        <dt>16/12/2026</dt><dd>Governing Council monetary policy meeting (Day 1)</dd>
        <dt>17/12/2026</dt><dd>Governing Council monetary policy meeting (Day 2), followed by press conference</dd>
        <dt>24/02/2027</dt><dd>Governing Council non-monetary policy meeting (virtual)</dd>
        <dt>01/10/2026</dt><dd>Governing Council monetary policy meeting (Day 2)</dd>
        </dl></div></main>'''

        items = feeds.parse_ecb_calendar(html, dt.date(2026, 11, 28))
        self.assertEqual([x[1] for x in items], ['2026-12-16', '2026-12-17'])
        self.assertIn('第1日', items[0][0])
        self.assertIn('含新闻发布会', items[1][0])
        self.assertEqual(items[0][2:5], ('欧洲央行', feeds.ECB_CALENDAR, 'calendar'))


if __name__ == '__main__':
    unittest.main()
