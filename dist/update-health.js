/* Shared official-calendar health gate. Unknown/expired metadata always stops signals. */
'use strict';
function TFXHealth(s, now=Date.now()) {
  if (!s || s.signals_allowed !== true || !['UPDATED','NO_NEW_DATA'].includes(s.update_status))
    return {ok:false,error:s?.error || '公式価格未検証：新規売買の判定を停止しています。'};
  const deadline=Date.parse(s.valid_until), attempt=Date.parse(s.last_attempt_at);
  if (!s.last_success_at || !Number.isFinite(deadline) || !Number.isFinite(attempt) || attempt>now+300000 || now>=deadline)
    return {ok:false,error:'公式カレンダーの次回公開確認期限を超過、または未確認です。保存済み価格で新規売買を判断しないでください。'};
  if (!s.contract_year || !s.data_date || s.data_date<s.expected_trade_date)
    return {ok:false,error:'年限または必要な最新取引日を確認できません。'};
  return {ok:true};
}
if(typeof module!=='undefined') module.exports=TFXHealth;
