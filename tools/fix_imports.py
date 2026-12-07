import json, re, subprocess, sys
from pathlib import Path
from collections import defaultdict
root = Path(sys.argv[1]); symtab = json.loads((root/"symtab.json").read_text())
for it in range(3):
    out = subprocess.run([sys.executable,"-m","pyflakes",str(root/"tela_studio")],capture_output=True,text=True).stdout
    need = defaultdict(set); unknown=set()
    for line in out.splitlines():
        m = re.match(r"(.+?\.py):\d+:\d+:? undefined name '(\w+)'", line)
        if not m: continue
        f, name = m.groups()
        if name in symtab:
            mod = symtab[name]
            selfmod = "tela_studio."+str(Path(f).relative_to(root/"tela_studio")).replace("/",".")[:-3]
            if mod != selfmod: need[f].add((mod,name))
        else: unknown.add((f,name))
    if not need: break
    for f, items in need.items():
        p = Path(f); s = p.read_text(encoding="utf-8")
        bymod = defaultdict(list)
        for mod,name in items: bymod[mod].append(name)
        block = "".join(f"from {m} import {', '.join(sorted(ns))}\n" for m,ns in sorted(bymod.items()))
        anchor = "import requests\n"
        s = s.replace(anchor, anchor + block, 1)
        p.write_text(s, encoding="utf-8")
print("unknown:", sorted(unknown))
