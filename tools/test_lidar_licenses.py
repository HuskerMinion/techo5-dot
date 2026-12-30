#!/usr/bin/env python3
"""lidar-rcp/check_licenses.py: what must stop the Echo Plus 2nd gen's Thread firmware from being shipped."""
import importlib.util
import os
import shutil
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('check_licenses', os.path.join(HERE, 'linux', 'lidar-rcp', 'check_licenses.py'))
lic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lic)

ZLIB = '/* SPDX-License-Identifier: Zlib */\n'
MSLA = '/* Your use of this software is governed by the terms of Silicon Labs Master Software License\n * Agreement (MSLA) */\n'
RAIL = '/sdk/autogen/librail_release/librail_efr32xg12_gcc_release.a(rail.o)'


class CheckLicenses(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.items = [RAIL, '/opt/gcc-arm/arm-none-eabi/lib/libc_nano.a(memcpy.o)']
        self.source('src/main.c', ZLIB + 'int main(void) { return 0; }\n')

    def write(self, path, text):
        path = os.path.join(self.d, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write(text)

    def source(self, path, text, headers=()):
        self.write(path, text)
        obj = 'build/release/' + path.rsplit('.', 1)[0]
        self.write(obj + '.d', '%s.o: %s \\\n %s\n%s' % (obj, path, ' '.join(headers), ''.join(h + ':\n' for h in headers)))
        self.items.append(obj + '.o')

    def bad(self):
        self.write('build/release/x.map', 'Linker script and memory map\n' +
                   ''.join(' .text 0x0800 0x10 %s\n' % i for i in self.items))
        return '\n'.join(sorted(lic.check(self.d)[0]))

    def test_free_parts_pass(self):
        self.write('inc/names.h', MSLA + '#define RESET 1\ntypedef struct { int a; } t;\nint f(void);\n')
        self.source('src/a.c', ZLIB + 'int a = RESET;\n', ['inc/names.h'])
        self.assertEqual(self.bad(), '')

    def test_an_msla_source_stops_it_wherever_the_license_is_named(self):
        self.source('src/late.c', ZLIB + '/* %s */\n' % ('x' * 6000) + MSLA)
        self.assertIn('source ' + os.path.join(self.d, 'src/late.c'), self.bad())

    def test_two_sources_of_one_name_are_both_checked(self):
        self.source('one/radio.c', ZLIB)
        self.source('two/radio.c', MSLA)
        self.assertIn('two/radio.c', self.bad())

    def test_generated_sources_are_checked_too(self):
        self.source('autogen/sl_event_handler.c', 'void f(void) {}\n')
        self.assertEqual(self.bad(), '')
        self.source('autogen/other.c', 'void g(void) {}\n')
        self.assertIn('autogen/other.c', self.bad())
        self.source('autogen/sl_uartdrv_init.c', MSLA)
        self.assertIn('autogen/sl_uartdrv_init.c', self.bad())

    def test_code_from_an_msla_header_stops_it_when_used(self):
        self.write('inc/api.h', MSLA + '__STATIC_INLINE int valid(const void *p)\n{\n  return p != 0;\n}\n'
                   '#define KICK(x) do { \\\n  poke(x); } while (0)\n')
        self.source('src/quiet.c', ZLIB + '/* valid( and KICK( only in a comment */\n', ['inc/api.h'])
        self.assertEqual(self.bad(), '')
        self.source('src/calls.c', ZLIB + 'int x(void) { return valid(0); }\n', ['inc/api.h'])
        self.source('src/kicks.c', ZLIB + 'void y(void) { KICK(1); }\n', ['inc/api.h'])
        self.assertRegex(self.bad(), r'KICK from \S+api.h, used in \S+kicks.c')
        self.assertRegex(self.bad(), r'valid from \S+api.h, used in \S+calls.c')

    def test_a_library_is_known_by_its_own_path(self):
        self.items.append('/sdk/autogen/librail_module/librail_efr32xg12_gcc_release.a(rail.o)')
        self.items.append('/sdk/libnvm3_CM4_gcc.a(nvm3.o)')
        self.assertIn('librail_module', self.bad())
        self.assertIn('libnvm3_CM4_gcc.a', self.bad())

    def test_an_object_without_its_source_list_stops_it(self):
        self.items.append('build/release/lost.o')
        self.assertIn('no .d file for build/release/lost.o', self.bad())


if __name__ == '__main__':
    unittest.main()
