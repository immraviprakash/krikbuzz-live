"""Offline browser fixtures from the production scorer. No database or network."""
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from app.domain.cricket import advance, start, window, recap
from app.domain.intelligence import commentary
from app.domain.squads import toss

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
MOMENTS = ["0","1","2","3","4","6","nb","wd","6","c2","b1","lb4","wd4","nb4","nb6","nb:roS","0","wd:st","appeal"]

def info(n, first):
    class Choice:
        def choice(self, items):
            bowl = n%2==0
            return items[int(bowl)] if isinstance(items[0],str) else 3-first if bowl else first
    return toss(n,NOW,NOW+timedelta(seconds=2.5),Choice())

def generate(n,first,script):
    s=start(info(n,first))
    balls=[]
    def snapshot():
        return dict(**s,battingOrder=s["toss"]["order"],window=window(s),lastSeq=len(balls),
                    balls=list(balls[-36:]),recap=recap(s) if s["result"] else None)
    result={"opening":snapshot()}
    for j,code in enumerate(script,1):
        assert not s["result"]
        s,b=advance(s,code)
        b.update(seq=j,committedAt=NOW.isoformat(),comment=commentary(b,balls[-2:])[0])
        if s["result"]:
            s["upcoming"]=b["upcoming"]=info(n+1,3-first)
        balls.append(b)
        if b["innings"]==1 and b["ended"]:
            result["interval"]=snapshot()
    result["final"]=snapshot()
    result["balls"]=balls
    if s["result"]:
        _,next_ball=advance(s,"1")
        result["next"]=dict(next_ball,seq=len(balls)+1)
    return result

def fixtures():
    innings=(["1","4","0","1","2","1"]*20)
    for i in [6,26,51,61,93,108]:
        innings[i]="W"
    scenarios={}
    for first,club in [(1,"waves"),(2,"bulls")]:
        scenarios[club]=generate(first,first,MOMENTS)
        scenarios[club+"Runs"]=generate(3+first,first,innings+["1","0","2","4","1","0"]*20)
        scenarios[club+"Wickets"]=generate(6+first,3-first,innings+["W"]*5+["1"]*74+["4"]*22+["6"]+["6"])
    scenarios["badges"]=generate(17,2,["wd:st","nb:roS","nb4","nb6","nbb1","nblb4","wd2","wd1:roN","lb1","0","1","4","2","0"])
    scenarios["fast"]=generate(11,1,["4"]+["W"]*10+["nb4"])
    scenarios["wide"]=generate(12,2,["W"]*19+["wd"])
    scenarios["one"]=generate(13,2,["1"]+["W"]*20)
    scenarios["tie"]=generate(14,1,["W"]*20)
    scenarios["last"]=generate(15,1,["W"]*10+["0"]*119+["6"])
    scenarios["long"]=generate(16,2,["0"]*5+["wd"]*8+["nb6","lb1"])
    return scenarios

if __name__=="__main__":
    print(json.dumps(fixtures(),separators=(",",":")))
