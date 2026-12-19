"""Metadata only. Never return arbitrary paths, contents or follow links."""
import hashlib,os,re,stat
from pathlib import Path
import s6_reader

TOOLS={"list_directory","find_files","get_file_hash","inspect_project"}
ROOTS=("baseline","experiments","results","reports")
DENY=re.compile(r"password|secret|credential|token|private.key|api.key|\.env",re.I)
EXT={".py",".zip",".csv",".json",".md"}

def safe(p,base):
    meta=p.lstat()
    return (not getattr(meta,"st_file_attributes",0)&stat.FILE_ATTRIBUTE_REPARSE_POINT
            and not p.is_symlink() and p.resolve()==base/p.relative_to(base)
            and (p.is_dir() or (p.is_file() and meta.st_nlink==1)))

def parts(path):
    if path=="":return ()
    if len(path)>360 or not all(re.fullmatch(r"[\w()-][\w(). -]{0,159}",p)
        and p.rstrip(" .")==p and not DENY.search(p) for p in path.split("/")):
        raise ValueError()
    return tuple(path.split("/"))

def allowed(path,base,project):
    rel=path.relative_to(base)
    parts(rel.as_posix())
    if project=="stock" and rel.parts[0] not in ROOTS:return False
    if project=="s5" and (rel.parts[0].lower().startswith("v") is False and
            not rel.parts[0].startswith("fresh_start_live_parity_")):return False
    return safe(path,base) and (path.is_dir() or path.suffix.lower() in EXT)

def dispatch(legacy,tool,project="stock",path="",keyword="",limit=25,offset=0,expected=""):
    if project not in ("stock","s5") or tool not in TOOLS:raise ValueError()
    base=(s6_reader.DB.parents[1] if project=="stock" else legacy).resolve(strict=True)
    folder=base
    for token in parts(path):
        folder=folder/token
        if not allowed(folder,base,project):raise ValueError()
    if tool=="get_file_hash":
        if not folder.is_file() or folder.stat().st_size>536870912:raise ValueError()
        if expected and not re.fullmatch("[0-9a-fA-F]{64}",expected):raise ValueError()
        h=hashlib.sha256()
        with folder.open("rb") as f:
            before=os.fstat(f.fileno())
            for chunk in iter(lambda:f.read(1024*1024),b""):h.update(chunk)
            after=os.fstat(f.fileno())
        if (before.st_mtime_ns,before.st_size)!=(after.st_mtime_ns,after.st_size):raise ValueError()
        return dict(project=project,path=path,sha256=h.hexdigest(),bytes=before.st_size,
                    matches=h.hexdigest()==expected.lower() if expected else None)
    if not folder.is_dir():raise ValueError()
    s6_reader.number(limit,1,50)
    s6_reader.number(offset)
    q=s6_reader.term(keyword).casefold()
    if tool=="find_files" and not q:raise ValueError()
    rows=[]
    stack=[folder]
    visited=0
    while stack:
        current=stack.pop()
        with os.scandir(current) as entries:
            children=sorted(entries,key=lambda x:x.name)
        for entry in children:
            visited+=1
            if visited>50000:raise ValueError()
            try:
                directory=entry.is_dir(follow_symlinks=False)
                if tool=="find_files" and not directory and q not in entry.name.casefold():continue
                child=Path(entry.path)
                if len(rows)>=offset+limit+1 and tool=="find_files":
                    return dict(project=project,rows=rows[offset:offset+limit],has_more=True,next_offset=offset+limit)
                if not allowed(child,base,project):continue
                if tool=="find_files" and child.is_dir():
                    stack.append(child)
                    continue
                if q not in child.name.casefold():continue
                rows.append(dict(path=child.relative_to(base).as_posix(),
                                 kind="directory" if child.is_dir() else "file",
                                 bytes=None if child.is_dir() else child.stat().st_size))
            except (OSError,ValueError):continue
    return dict(project=project,rows=rows[offset:offset+limit],total=len(rows),
                next_offset=offset+limit if offset+limit<len(rows) else None)
