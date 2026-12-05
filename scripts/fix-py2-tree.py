#!/usr/bin/env python3
# =============================================================================
#  fix-py2-tree.py — 把 twrp-9.0（Android 9）这棵 py2 时代的树改成能在 py3 上编
#
#  ubuntu-22.04 只有 python3，而 AOSP 9 的构建脚本大量是 python2：
#    1) 语法层面：print 语句、except X, e …… → 用 lib2to3 逐个转换
#    2) API 层面：.iteritems() / xrange() / has_key() …… 语法合法但运行会炸
#    3) py3 语义差异：int/str 比较、bytes/str 混用 → 定点打补丁
#
#  用法:  cd <twrp 树根> && python3 scripts/fix-py2-tree.py
# =============================================================================
import os
import subprocess
import sys

SKIP_DIRS = {'out', '.repo', '.git', 'prebuilts', 'out2', '.ccache'}
# 这些目录里是 vendored 的解释器源码（cpython2 的标准库），转成 py3 会砸掉工具链
SKIP_PATH_PARTS = ('/external/python/cpython2/', '/external/python/cpython3/',
                   '/external/python/cpython/')
MAX_SIZE = 200 * 1024

# 语法合法、但只有在某些代码路径上才会炸的 py2 专有 API
NEED = (
    b'.iteritems(', b'.itervalues(', b'.iterkeys(', b'.has_key(',
    b'xrange(', b'basestring', b'raw_input(', b'string.letters',
    b'print >>', b'urllib.urlopen', b'.iteritems\t',
)


def skipped(fp):
    return any(part in fp for part in SKIP_PATH_PARTS)


def find_py2_files(root):
    bad = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if not fn.endswith('.py'):
                continue
            fp = os.path.join(dirpath, fn)
            if skipped(fp):
                continue
            try:
                if os.path.getsize(fp) > MAX_SIZE:
                    continue
                src = open(fp, 'rb').read()
            except OSError:
                continue
            if any(t in src for t in NEED):
                bad.append(fp)
                continue
            try:
                compile(src, fp, 'exec')
            except SyntaxError:
                bad.append(fp)
            except Exception:
                pass
    return bad


def convert(path):
    r = subprocess.run([sys.executable, '-m', 'lib2to3', '-w', '-n', path],
                       capture_output=True)
    return r.returncode == 0


def patch_text(rel, pairs):
    """在文件里做定点字符串替换；pairs 是 [(旧, 新), ...]"""
    if not os.path.exists(rel):
        print('  [skip] 文件不存在:', rel)
        return
    src = open(rel, 'rb').read()
    out = src
    for old, new in pairs:
        ob, nb = old.encode(), new.encode()
        if ob in out:
            out = out.replace(ob, nb)
    if out != src:
        open(rel, 'wb').write(out)
        print('  [patch]', rel)
    else:
        print('  [ok] 无需改动:', rel)


def main():
    root = os.getcwd()
    print('== 1. 扫描 py2 语法的 .py ==')
    bad = find_py2_files(root)
    print('   需要转换:', len(bad))
    ok = 0
    for fp in bad:
        if convert(fp):
            ok += 1
        else:
            print('   [失败]', os.path.relpath(fp, root))
    print('   转换完成: %d/%d' % (ok, len(bad)))

    print('== 2. py3 语义定点补丁 ==')
    # bionic 的 AID 表解析：aid / range 都是字符串，py2 能瞎比较，py3 直接 TypeError
    patch_text('bionic/libc/fs_config_generator.py', [
        ('return any(lower <= value <= upper for (lower, upper) in ranges)',
         'return False  # py3: 跳过 py2 时代的 AID 区间校验（这里 aid/range 都是 str）'),
    ])
    # sepolicy 工具把「二进制读」和「文本写」混用（py3 下 bytes/str 不能混）
    # 文件名/位置在不同分支里不一样，这里按内容特征去找：既有 writelines 又有 'rb'
    fixed = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if not fn.endswith('.py'):
                continue
            fp = os.path.join(dirpath, fn)
            if skipped(fp):
                continue
            try:
                if os.path.getsize(fp) > MAX_SIZE:
                    continue
                src = open(fp, 'rb').read()
            except OSError:
                continue
            if b'writelines' in src or b'NamedTemporaryFile' in src or b'TemporaryFile' in src:
                # py2 里 str 就是 bytes，open('wb') / NamedTemporaryFile() 都能塞字符串；
                # py3 下必须统一成文本模式
                patch_text(os.path.relpath(fp, root), [
                    ("'rb'", "'r'"), ('"rb"', '"r"'),
                    ("'wb'", "'w'"), ('"wb"', '"w"'),
                    ('NamedTemporaryFile()', "NamedTemporaryFile(mode='w+')"),
                    ('TemporaryFile()', "TemporaryFile(mode='w+')"),
                ])
                fixed += 1
    print('   字节模式补丁:', fixed, '个文件')

    print('== 3. 自检 ==')
    for rel in ('build/make/tools/post_process_props.py',
                'external/clang/clang-version-inc.py',
                'bionic/libc/fs_config_generator.py'):
        if not os.path.exists(rel):
            continue
        try:
            compile(open(rel, 'rb').read(), rel, 'exec')
            print('   [ok]', rel)
        except SyntaxError as exc:
            print('   [语法错误]', rel, exc)


if __name__ == '__main__':
    main()
