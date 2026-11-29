import json
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
from project_paths import PROJECT_ROOT
from tkinter.scrolledtext import ScrolledText
from backend.coursework.engine import extract, generate

BASE = PROJECT_ROOT


class App:
    def __init__(self, root):
        self.root=root
        root.title("课件知识点与习题工作台 · 谭哲轩")
        root.geometry("1050x705"); root.minsize(760,510)
        main=ttk.Frame(root,padding=16); main.pack(fill="both",expand=True)
        ttk.Label(main,text="课件知识点与习题工作台",font=("Microsoft YaHei",18,"bold")).pack(anchor="w")
        bar=ttk.Frame(main); bar.pack(fill="x",pady=(10,6))
        ttk.Button(bar,text="打开 PPTX",command=self.choose).pack(side="left")
        ttk.Button(bar,text="载入演示课件",command=lambda:self.load(BASE/"样例"/"电路基础.pptx")).pack(side="left",padx=5)
        self.status=tk.StringVar(value="选择一份含可编辑文字的课件开始。")
        ttk.Label(main,textvariable=self.status,wraplength=800).pack(anchor="w",pady=(0,8))
        panes=ttk.Panedwindow(main,orient="horizontal"); panes.pack(fill="both",expand=True)
        left=ttk.Frame(panes,padding=5); right=ttk.Frame(panes,padding=5)
        panes.add(left,weight=1);panes.add(right,weight=3)
        ttk.Label(left,text="目标知识点（Ctrl / Shift 多选）").pack(anchor="w")
        self.lst=tk.Listbox(left,selectmode="extended",exportselection=False,width=30)
        self.lst.pack(fill="both",expand=True,pady=5)
        self.lst.bind("<<ListboxSelect>>",lambda _:self.show_source())
        ttk.Button(left,text="全选知识点",command=self.select_all).pack(anchor="w")
        actions=ttk.Frame(right); actions.pack(fill="x",pady=(0,6))
        ttk.Label(actions,text="题量").pack(side="left")
        self.count=tk.StringVar(value="3"); ttk.Spinbox(actions,from_=1,to=100,textvariable=self.count,width=4).pack(side="left",padx=5)
        ttk.Button(actions,text="生成并对比",command=self.run).pack(side="left")
        self.exp=ttk.Button(actions,text="导出本次结果",command=self.save,state="disabled")
        self.exp.pack(side="left",padx=5)
        self.box=ScrolledText(right,wrap="word",font=("Microsoft YaHei",10),padx=10,pady=8)
        self.box.pack(fill="both",expand=True); self.result=None; self.data=None
        self.write("先打开课件，选中知识点可查看来源原文。\n\n本版本地按规则生成复习题；“覆盖”表示题目关联到的目标知识点，实际考查效果需要人工核对。")
        self.count.trace_add("write",lambda *_:self.show_source())

    def write(self,s):
        self.box.configure(state="normal"); self.box.delete("1.0","end");self.box.insert("end",s);self.box.configure(state="disabled")
    def choose(self):
        path=filedialog.askopenfilename(filetypes=[("PowerPoint 课件","*.pptx")])
        if path:self.load(Path(path))
    def load(self,path):
        try:data=extract(path)
        except Exception as e:
            messagebox.showerror("读取失败",f"请确认文件是可打开的 .pptx 课件。\n{e}");return
        self.data=data;self.path=path;self.lst.delete(0,"end")
        for p in data["points"]:
            pages=sorted({e["page"] for e in p["evidence"]})
            self.lst.insert("end",f"{p['id']}  {p['name']}  · 页 {','.join(map(str,pages))}")
        self.status.set(f"{path.name} ｜ {data['pages']} 页 ｜ {len(data['points'])} 个候选知识点 ｜ 未提取正文页：{data['skipped'] or '无'}")
        self.select_all()
    def select_all(self):
        self.lst.selection_set(0,"end"); self.show_source()
    def chosen(self):return [self.data["points"][i] for i in self.lst.curselection()] if self.data else []
    def show_source(self):
        self.result=None;self.exp.configure(state="disabled")
        out=[]
        for p in self.chosen():
            out.append(f"{p['id']}  {p['name']}")
            out.extend(f"  第{e['page']}页《{e['title'] or '无标题'}》：{e['text']}" for e in p["evidence"]);out.append("")
        self.write("\n".join(out) or "没有选中的知识点。仅含图片的课件暂不支持。")
    def run(self):
        try:
            n=int(self.count.get())
            if not 1<=n<=100: raise ValueError("题量范围为1至100。")
            ids=[p["id"] for p in self.chosen()]
            planned=generate(self.data,ids,n); baseline=generate(self.data,ids,n,"order")
        except (ValueError,TypeError) as e:
            messagebox.showinfo("请检查输入",str(e));return
        self.result=dict(file=self.path.name,knowledge=self.chosen(),coverage=planned,baseline=baseline)
        summary=lambda r:f"{len(r['covered'])}/{len(ids)} 个目标知识点"
        out=[f"相同题量和候选题池下的规则对比",f"优先覆盖：{summary(planned)}    按课件顺序：{summary(baseline)}",
             f"请求 {n} 题，实际 {planned['generated']} 题；未覆盖：{', '.join(planned['missing']) or '无'}。",
             "覆盖数按题目关联计算，题意与答案需人工复核。"]
        if planned['generated']<n:out.append("可用候选题不足，已停止出题。")
        for title,r in [("优先覆盖",planned),("按课件顺序",baseline)]:
            out.append("\n—— "+title+" ——")
            for i,q in enumerate(r["questions"],1):
                out.append(f"\n{i}. {q['stem']}\n参考答案：{q['answer']}\n知识点：{q['point']} {q['concept']} ｜ 来源：第{q['source_page']}页\n课件原文：{q['source_text']}")
        self.write("\n".join(out));self.exp.configure(state="normal")
    def save(self):
        if not self.result:return
        dest=filedialog.asksaveasfilename(defaultextension=".json",initialfile=self.path.stem+"_出题记录.json",filetypes=[("JSON 记录","*.json")])
        if dest:Path(dest).write_text(json.dumps(self.result,ensure_ascii=False,indent=2),encoding="utf-8")

if __name__=="__main__":
    root=tk.Tk(); App(root);root.mainloop()
