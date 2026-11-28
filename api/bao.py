import contextlib, datetime as dt, json, sys
import baostock as bs
from .catalog import BAO
from .timing import clock

def main():
    rows=[];last=clock('XSHG')['last'];start=(dt.date.today()-dt.timedelta(days=180)).isoformat()
    if not last:raise RuntimeError('exchange calendar unavailable')
    with contextlib.redirect_stdout(sys.stderr):
        if bs.login().error_code!='0':raise RuntimeError('BaoStock unavailable')
        try:
            for key,symbol in BAO.items():
                r=bs.query_history_k_data_plus(symbol,'date,close,amount',start_date=start,end_date=last,frequency='d',adjustflag='3')
                if r.error_code!='0':raise RuntimeError('BaoStock query failed')
                while r.next():
                    day,val,amount=r.get_row_data()
                    if val and float(val)>0:rows.append((key,day,float(val),'https://www.baostock.com/baostock/index.php',float(amount) if amount else None,None))
        finally:bs.logout()
    print('FINBOARD_JSON');print(json.dumps(rows))
if __name__=='__main__':main()
