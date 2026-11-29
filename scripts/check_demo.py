"""Build the original teaching fixtures and reproduce the recorded smoke test."""
import json
from pathlib import Path
from project_paths import PROJECT_ROOT
from tempfile import TemporaryDirectory
from pptx import Presentation
from pptx.util import Inches
from backend.coursework.engine import extract, generate

BASE=PROJECT_ROOT

def fixture(path, groups, table=False):
    prs=Presentation()
    for title, paragraphs in groups:
        slide=prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text=title
        slide.placeholders[1].text="\n".join(paragraphs)
    if table:
        s=prs.slides.add_slide(prs.slide_layouts[5]);s.shapes.title.text="触发器"
        t=s.shapes.add_table(2,2, Inches(1), Inches(2), Inches(8), Inches(2)).table
        for i, row in enumerate([["触发沿","时钟信号发生指定跳变的时刻。"],["保持时间","有效时钟沿之后数据须保持稳定的最短时间。"]]):
            for j,x in enumerate(row):t.cell(i,j).text=x
    prs.save(path)

def main():
    d=BASE/"样例"; d.mkdir(exist_ok=True)
    f=d/"电路基础.pptx"
    fixture(f,[("电路基础",[]),("电流与电阻",["欧姆定律：理想线性电阻的端电压等于电流与电阻的乘积。",
            "欧姆定律：电阻保持不变时，电流与端电压成正比。"]),
            ("串联电路",["电阻串联：流过各个元件的电流相同，各段电压之和等于总电压。"]),
            ("并联电路",["电阻并联：各支路两端电压相同，各支路电流之和等于总电流。"])])
    second=d/"数字电路.pptx"
    fixture(second,[("数字电路",[]),("组合逻辑",["与门：仅当全部输入均为高电平时，输出才为高电平。"]),
                    ("时序约束",["建立时间：有效时钟沿之前数据须保持稳定的最短时间。"])],True)
    report=[]
    for path in (f,second):
        data=extract(path); ids=[p["id"] for p in data["points"]]
        report.append(dict(file=path.name,input_type="自编文字课件",knowledge=data,
            coverage=generate(data,ids,3),baseline=generate(data,ids,3,"order")))
    a,b=report
    assert len(a["coverage"]["covered"])==3 and len(a["baseline"]["covered"])==2
    assert a["knowledge"]["skipped"]==[1] and a["baseline"]["missing"]==["K3"]
    assert [p["name"] for p in b["knowledge"]["points"]][-2:]==["触发沿","保持时间"]
    assert len(b["coverage"]["missing"])==1
    subset=generate(a["knowledge"],["K3"],5)
    assert subset["generated"]==1 and subset["questions"][0]["source_page"]==4
    with TemporaryDirectory() as td:
        tmp=Path(td)/"repeat.pptx"
        fixture(tmp,[("第一页",["门限：电平转换的参考值。"]),("第二页",["门限：电平转换的参考值。"])])
        data=extract(tmp);assert [e["page"] for e in data["points"][0]["evidence"]]==[1,2]
        assert generate(data,["K1"],3)["generated"]==1
    (d/"运行记录.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    for r in report:
        print(r['file'], 'targets',len(r['knowledge']['points']),'coverage',r['coverage']['covered'],'baseline',r['baseline']['covered'])

if __name__=='__main__':main()
