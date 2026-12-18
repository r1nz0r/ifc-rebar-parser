"""Offline Tekla IFC reinforcing bar export. See README.md."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile


def prop(value):
    p,sep,k=value.rpartition(".")
    if not (p and sep and k):
        raise argparse.ArgumentTypeError("Use exact Pset.Property")
    return p,k


class CommandParser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(64, f"{self.prog}: {message}\n")


def options(args):
    p=CommandParser(description="Арматура из локального IFC; исходник открывается только для чтения.")
    sub=p.add_subparsers(dest="action",required=True)
    i=sub.add_parser("inspect",help="Состав модели (без экспорта геометрии)")
    i.add_argument("input",type=Path)
    i.add_argument("--list-properties",action="store_true",help="Показать названия доступных свойств без значений")
    e=sub.add_parser("extract",help="Извлечь данные в JSON")
    e.add_argument("input",type=Path)
    e.add_argument("-o","--output",type=Path,required=True)
    e.add_argument("--name-pset-property",metavar="Pset.Property",type=prop,
                   help="Явный источник названия. Нет значения → null, без подмены именем")
    e.add_argument("--count-pset-property",metavar="Pset.Property",type=prop,
                   help="Известное свойство количества в группе; не создаёт копии")
    e.add_argument("--diameter-pset-property",metavar="Pset.Property",type=prop,
                   help="Свойство номинального диаметра с указанной единицей или IFC-типом длины")
    e.add_argument("--force",action="store_true",help="Разрешить атомарную замену существующего .json")
    if args and args[0] not in {"inspect","extract","-h","--help"}: args=["extract",*args]
    return p.parse_args(args)


def write_json(path, data, force):
    # Same directory: an interrupted export never truncates the previous result.
    fd,tmp=tempfile.mkstemp(prefix=".rebar-",suffix=".part",dir=path.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8",newline="\n") as f:
            json.dump(data,f,ensure_ascii=False,allow_nan=False,separators=(",",":"))
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        if force:
            os.replace(tmp,path)
        elif os.name=="nt":
            os.rename(tmp,path)  # Windows does not overwrite existing destination.
        else:
            os.link(tmp,path)
    finally:
        try: os.unlink(tmp)
        except FileNotFoundError: pass


def run(argv):
    a=options(list(argv))
    try:
        import ifcopenshell
        from rebar_extract import extract, inspect_file, SCHEMAS
    except (ImportError,OSError) as exc:
        print(f"IFC-модуль не загрузился ({exc}). Запустите в том Python, где работает импорт ifcopenshell.",file=sys.stderr)
        return 1
    try:
        src=a.input.resolve(strict=True)
        if src.suffix.lower()!=".ifc" or not src.is_file(): raise ValueError("Нужен обычный STEP-файл .ifc")
        if a.action=="extract":
            dst=a.output
            if dst.suffix.lower()!=".json" or dst.resolve()==src: raise ValueError("Выход должен быть отдельным файлом .json")
            if dst.exists() and os.path.samefile(src,dst): raise ValueError("Выход ссылается на исходный IFC")
            if dst.exists() and not a.force: raise FileExistsError("JSON уже существует: новое имя либо --force")
        before=src.stat()
        model=ifcopenshell.open(str(src))
        if model.schema not in SCHEMAS: raise ValueError(f"Схема {model.schema} не входит в профиль IFC2X3/IFC4")
        if a.action=="inspect":
            print(json.dumps(inspect_file(model,a.list_properties),ensure_ascii=False,indent=2))
            return 0
        with src.open("rb") as f:
            digest=hashlib.sha256()
            for chunk in iter(lambda:f.read(1024*1024),b""): digest.update(chunk)
        data=extract(model,digest.hexdigest(),a.name_pset_property,a.count_pset_property,a.diameter_pset_property)
        after=src.stat()
        if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns): raise ValueError("Исходный IFC изменился во время чтения")
        write_json(dst,data,a.force)
        print(json.dumps({"status":data["status"],**data["summary"]},ensure_ascii=True))
        return 2 if data["status"]=="partial" else 0
    except (OSError,ValueError,TypeError,RuntimeError,AttributeError,KeyError,IndexError,OverflowError) as exc:
        print("Ошибка:",str(exc),file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(run(sys.argv[1:]))
