"""Small, deterministic checks for Web review and backward-compatible publication."""
import asyncio
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from crafts_tod_mask import (
    AutoMaskDirectories, MaskDocument, SharedRegion, build_mask, discover_groups,
    load_beam_averaged_tod_with_auto_masks, load_mask_document, mask_path,
)
import crafts_tod_native_web as web
from create_cell_demo import create_demo
import test_native_navigation as navigation


class ReviewTests(unittest.TestCase):
    setUp = navigation.NavigationTests.setUp
    aggregate = navigation.NavigationTests.aggregate

    def scope(self):
        s = self.state
        return dict(group_key=s.group.key, revision=s.revision, beam=s.selected_beam, view_mode=s.view_mode)

    def test_exception_projection_and_upstream_import(self):
        s = self.state
        s.view_mode = 'single'
        s.review_edit(dict(action='region', operation='delete', scope='global', pol=0,
                           index=0, kind='frequency_ranges_mhz', geometry=[1300.,1301.], **self.scope()))
        s.review_edit(dict(action='quality', target='M01', label=2, **self.scope()))
        paths = asyncio.run(s.save())
        target = Path(paths[0])
        legacy = json.loads(target.read_bytes())
        self.assertNotIn("beam_quality_labels", legacy)
        self.assertNotIn("shared_regions", legacy)
        self.assertEqual(legacy['authoring_scope_schema'], 'global-plus-per-beam-v1')
        self.assertEqual(legacy['polarizations'][0]['frequency_ranges_mhz'], [])
        for path in paths[1:]:
            with np.load(path, allow_pickle=False) as z:
                beam = z["beam"].item()
                self.assertEqual(z['source_json'].item(), str(target.resolve()))
                self.assertEqual(z['mask'].sum(), 0 if beam=='M01' else 6)
                self.assertNotIn('quality_label', z.files)
                self.assertEqual(legacy['beam_polarizations'][beam][0]['frequency_ranges_mhz'],
                                 [] if beam=='M01' else [[1300.,1301.]])
        restored = load_mask_document(target, s.group)
        self.assertEqual(restored.shared_regions[0].excluded_beams, ['M01'])
        self.assertEqual(restored.beam_quality_labels, {'M01':2})
        # The sidecar itself uses the upstream expanded JSON schema.
        upstream = self.root/'upstream.json'
        upstream.write_bytes(next(target.parent.glob('*.review')).read_bytes())
        self.assertEqual(load_mask_document(upstream, s.group), restored)
        legacy['saved_at_utc'] = 'legacy editor'
        target.write_text(json.dumps(legacy))
        rewritten = load_mask_document(target, s.group)
        self.assertFalse(rewritten.shared_regions)
        for beam in s.group.beams:
            np.testing.assert_array_equal(build_mask(s.frequency,3,rewritten,0,beam),
                                          build_mask(s.frequency,3,restored,0,beam))

    def test_single_drag_delete_all_intersections_preserves_other_beams(self):
        s = self.state
        s.view_mode, s.selected_beam = "single", "M03"
        d = s.document
        d.polarizations[1].time_ranges_records = [[1,2]]
        d.shared_regions = [SharedRegion(0,'boxes',dict(frequency_mhz=[1301.,1302.],records=[0,3]),['M05'])]
        d.beam_polarizations["M03"][0].time_ranges_records = [[1,2]]
        d.beam_polarizations["M02"][1].frequency_ranges_mhz = [[1302.,1303.]]
        d.beam_polarizations["M03"][1].time_ranges_records = [[2,3]]
        def dense(doc,beam):
            return np.stack([build_mask(s.frequency,3,doc,p,beam) for p in (0,1)],axis=-1)
        before = {beam:dense(d,beam) for beam in s.group.beams}
        def erase(both):
            s.edit(dict(mode="delete", pol=0, both=both, cells=dict(c0=1,c1=2,r0=1,r1=2), **self.scope()))
        erase(False)
        self.assertFalse(dense(s.document,"M03")[:,:,0].any())
        np.testing.assert_array_equal(dense(s.document,"M03")[:,:,1],before["M03"][:,:,1])
        s.undo()
        erase(True)
        expected = np.zeros((3,4,2),bool)
        expected[2,:,1]=True
        np.testing.assert_array_equal(dense(s.document,'M03'),expected)
        revision=s.revision
        erase(True)
        self.assertEqual(s.revision,revision)
        self.assertEqual(len(s.undo_stack),1)
        paths=asyncio.run(s.save())
        restored=load_mask_document(paths[0],s.group)
        for path in paths[1:]:
            with np.load(path,allow_pickle=False) as z:
                beam=z["beam"].item()
                target=expected if beam=="M03" else before[beam]
                np.testing.assert_array_equal(z["mask"],target)
                np.testing.assert_array_equal(dense(restored,beam),target)
        s.undo()
        for beam in s.group.beams:
            np.testing.assert_array_equal(dense(s.document,beam),before[beam])

    def test_mean_drag_delete_only_affects_common_layers(self):
        s=self.state
        s.document.beam_polarizations['M01'][0].time_ranges_records=[[0,3]]
        s.document.shared_regions=[SharedRegion(1,'frequency_ranges_mhz',[1300.,1301.],['M02'])]
        s.edit(dict(mode='delete',pol=0,both=True,cells=dict(c0=0,c1=1,r0=0,r1=1),**self.scope()))
        self.assertFalse(s.document.shared_regions)
        self.assertFalse(s.document.polarizations[0].frequency_ranges_mhz)
        self.assertEqual(s.document.beam_polarizations['M01'][0].time_ranges_records,[[0,3]])

    def test_guard_and_rollback(self):
        s = self.state
        target = Path(asyncio.run(s.save())[0])
        original = {p:p.read_bytes() for p in target.parent.iterdir()}
        s.dirty = True
        s.document.polarizations[0].frequency_ranges_mhz.clear()
        replace = Path.replace
        def fail_once(p, dest):
            if Path(dest) == target and p.name == target.name:
                raise OSError('injected rename failure')
            return replace(p, dest)
        with patch.object(Path, 'replace', fail_once), self.assertRaises(OSError):
            asyncio.run(s.save())
        self.assertTrue(s.dirty)
        for p, raw in original.items():
            self.assertEqual(p.read_bytes(),raw)
        target.write_bytes(original[target] + b' ')
        with self.assertRaisesRegex(ValueError, '磁盘标注'):
            asyncio.run(s.save())
        self.assertTrue(s.dirty)
        self.assertEqual(target.read_bytes(), original[target] + b' ')

    def test_move_in_single_never_moves_other_beams(self):
        s = self.state
        s.view_mode = 'single'
        s.frequency = np.array([1300.,1301.,1301.5,1304.])
        request = dict(action='region', scope='global', operation='move', dx=1,dy=0,
                       kind='frequency_ranges_mhz', geometry=[1300.,1301.], index=0, pol=0, **self.scope())
        s.review_edit(request)
        np.testing.assert_array_equal(build_mask(s.frequency,3,s.document,0,'M01')[0],[0,1,1,0])
        np.testing.assert_array_equal(build_mask(s.frequency,3,s.document,0,'M02')[0],[1,1,0,0])
        with self.assertRaises(ValueError):
            s.review_edit(request)
        s.undo()
        self.assertEqual(s.document,self.before)

    def test_inspection_uses_native_offset_and_single_beam_exceptions(self):
        s = self.state
        s.document = MaskDocument.empty(s.group)
        s.document.polarizations[0].time_ranges_records = [[0,1]]
        s.document.shared_regions = [SharedRegion(0,'time_ranges_records',[1,2],['M01'])]
        raw = np.arange(24).reshape(3,4,2).astype(float)
        auto = np.zeros_like(raw,dtype=bool)
        auto[2,2,:] = True
        from types import SimpleNamespace
        s.view_mode = 'single'
        s.single = SimpleNamespace(raw=raw, union_mask=auto, beam='M01')
        payload = dict(group_key=s.group.key,view_mode='single',view_label='M01',apply_auto=True)
        values = s.extract(payload, [1,3,1,3], 0)
        np.testing.assert_allclose(values,[[14,12],[15,13]])
        s.single.beam = payload['view_label'] = 'M02'
        self.assertEqual(s.extract(payload,[1,3,1,3],0)[0], [18.,None])
        spectrum, profile = s.extract(payload,[1,3,1,3],0,with_profile=True)
        self.assertEqual(spectrum, [[18.,None],[15.,13.]])
        self.assertEqual(profile["first_record"],1)
        self.assertEqual(profile["total_channels"],2)
        self.assertEqual(profile["valid_channels"],[[0,1],[2,1]])
        self.assertEqual(profile["mean_k"],[[None,18.],[12.,19.]])
        with self.assertRaises(ValueError):
            s.extract(payload,[1,3,1,3],1)

    def test_private_filter_reuses_mean_and_respects_short_tail(self):
        root = self.root/'review'
        create_demo(root,review=True)
        s = self.state
        s.groups = discover_groups(root/'data')
        s.args.one_channel_dir = root/'one_channel_rfi_v2_products'
        s.args.sat1380_dir = root/'satellite_rfi_1380_products'
        s.args.require_all_auto_masks = True
        s.dirty = False
        del s.schedule_spectrum
        async def run():
            await s.load(2,raise_errors=True)
            await s._spectrum_task
            base = s.mean_grid(True)
            self.assertEqual(s.aggregate.native_record_counts['M17'],126)
            layers = s.document.beam_polarizations['M05']
            layers[0].time_ranges_records = [[86,102]]
            s.manual_mean = True
            with patch.object(web,'load_beam_averaged_tod_with_auto_masks',
                              wraps=load_beam_averaged_tod_with_auto_masks) as reader:
                s.schedule_spectrum()
                await s._spectrum_task
                filtered = s.mean_grid(True)
                self.assertGreater(base[90,368,0]-filtered[90,368,0],.30)
                np.testing.assert_allclose(base[:,:,1], filtered[:,:,1],equal_nan=True)
                np.testing.assert_allclose(base[-2:], filtered[-2:],equal_nan=True)
                self.assertTrue(np.isnan(filtered[:,243]).all())
                self.assertTrue(np.isfinite(s.mean_grid(False)[:,243]).all())
                s.document.polarizations[0].time_ranges_records = [[30,40]]
                s.schedule_spectrum()
                await s._spectrum_task
                self.assertEqual(reader.call_count,1)
                payload=s.spectrum_payload(True)
                self.assertIsNone((await s.band_profile(payload))['mean_k'][0][32])
        asyncio.run(run())
