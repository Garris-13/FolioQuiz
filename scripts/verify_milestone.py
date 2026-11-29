"""Recheck the prototype and save a dated demonstration package."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import tkinter as tk
from PIL import ImageGrab
from desktop.app import App, BASE
from backend.coursework.engine import extract, generate
from scripts.check_demo import main as check

def main():
    import ctypes
    try: ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError): pass
    out=BASE.parent/'进度与汇报'/'2026-11-22_验证证据'
    out.mkdir(parents=True,exist_ok=True)
    check()
    root=tk.Tk(); root.geometry('1050x705+40+40')
    a=App(root); root.update()
    checks=[]
    a.load(BASE/'样例'/'电路基础.pptx'); root.update(); a.run(); root.update()
    assert len(a.result['coverage']['covered'])==3
    assert len(a.result['baseline']['covered'])==2
    assert a.result['coverage']['generated']==a.result['baseline']['generated']==3
    with patch('desktop.app.filedialog.asksaveasfilename',return_value=str(out/'电路基础_界面导出.json')):
        a.save()
    assert json.loads((out/'电路基础_界面导出.json').read_text(encoding='utf-8'))==a.result
    checks.append('GUI载入、生成、对比、JSON导出往返一致')
    root.lift();root.attributes('-topmost',True);root.update()
    def capture():
        x,y=root.winfo_rootx(),root.winfo_rooty()
        ImageGrab.grab(bbox=(x,y,x+root.winfo_width(),y+root.winfo_height())).save(out/'原型运行截图.png')
    root.after(700,capture);root.after(900,root.quit);root.mainloop()
    a.count.set('2'); assert a.result is None
    checks.append('修改题量后旧结果失效，不可误导出')
    a.lst.selection_clear(0,'end');a.show_source()
    with patch('desktop.app.messagebox.showinfo') as msg:
        a.run();assert msg.called
    checks.append('未选知识点时提示输入错误')
    a.load(BASE/'样例'/'数字电路.pptx');root.update();a.count.set('3');a.run()
    assert len(a.result['coverage']['covered'])==len(a.result['baseline']['covered'])==3
    (out/'数字电路_界面结果.json').write_text(json.dumps(a.result,ensure_ascii=False,indent=2),encoding='utf-8')
    checks.append('数字电路四个目标三道题，两种方法均为3/4')
    with TemporaryDirectory() as td:
        f=Path(td)/'bad.pptx';f.write_text('invalid',encoding='utf-8')
        with patch('desktop.app.messagebox.showerror') as msg:
            a.load(f);assert msg.called
    checks.append('损坏PPTX提示读取失败')
    root.destroy()
    checks.append('check_demo.py：来源页码、跨页归并、重复题过滤、表格读取、候选题不足全部通过')
    (out/'验证结果.json').write_text(json.dumps({'date':'2026-11-22','checks':checks,'scope':'自编课件及GUI检查；未进行真实课程测试或大模型实验'},ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(checks,ensure_ascii=False))

if __name__=='__main__':main()
