import unittest
from unittest.mock import patch

import boj_queue as q


class Queue(unittest.TestCase):
    def test_serial_requests_and_separate_writes(self):
        history = []
        def collect(batch):
            if 9 in batch:
                raise ValueError()
            return {n:str(n) for n in batch}
        def upload(pending):
            history.extend(pending)
            pending.clear()
        failures = q.drain([[n,n+1] for n in range(0,20,2)],q.BankBudget(30),collect,upload)
        self.assertEqual(failures,[9])
        self.assertEqual(history,[i for i in range(20) if i!=9])

    def test_two_failures_leave_room_for_unrelated_series(self):
        saved = {}
        def collect(batch):
            if batch[0] < 3:
                raise ValueError()
            return {batch[0]:True}
        failures = q.drain([[n] for n in range(6)],q.BankBudget(6),collect,saved.update)
        self.assertEqual(failures,[0,1,2])
        self.assertEqual(set(saved),{4,5})

    def test_transport_failure_preserves_completed(self):
        saved = {}
        def collect(batch):
            if batch==[1]:
                raise TimeoutError()
            return {0:'done'}
        with self.assertRaises(TimeoutError):
            q.drain([[0],[1],[2]],q.BankBudget(3),collect,saved.update)
        self.assertEqual(saved,{0:'done'})

    def test_merge_and_resume(self):
        spans = {}
        rows = [('X', str(n).zfill(20), 'u', 'ANNUAL','2000','2020') for n in range(500)]
        rows += [('X','missing','u','ANNUAL',None,None),('Y','b','u','ANNUAL','2001','2002')]
        jobs = q.split(rows,spans)
        batches = q.requests(jobs,{1},spans)
        self.assertLess(len(batches),len(jobs)-1)
        self.assertEqual(sorted(i for batch in batches for i in batch),[0,*range(2,len(jobs))])
        for batch in batches:
            self.assertEqual(len({jobs[i][:2] for i in batch}),1)
            codes = [c for i in batch for c in jobs[i][2]]
            self.assertLessEqual(len(codes),250)
            if 'missing' in codes:
                self.assertEqual(codes,['missing'])

    def test_budget_and_deadline(self):
        with patch.object(q.time,'sleep') as wait, patch.object(q.time,'monotonic',return_value=20), \
                patch('international.provider_catalog.download',return_value=b'bytes') as download:
            with self.assertRaises(q.CallLimit):
                q.HistoryBudget(5,19).get('test')
            budget = q.HistoryBudget(1,30)
            self.assertEqual(budget.get('test'),b'bytes')
            with self.assertRaises(q.CallLimit):
                budget.get('test')
            self.assertEqual(download.call_count,1)
            self.assertEqual(sum(c.args[0] for c in wait.call_args_list),10)

    def test_bad_remote_copy(self):
        def copy(action, src, dest, *args):
            if src == 'remote':
                folder = q.Path(dest)
                folder.mkdir()
                (folder / args[-1]).write_bytes(b'corrupt')
        with q.tempfile.TemporaryDirectory() as tmp, patch.object(q,'rclone',copy):
            done = {}
            pending = {0:b'good'}
            with self.assertRaises(ValueError):
                q.flush(q.Path(tmp),'remote',[('freq','db',{},0)],pending,done)
            self.assertFalse(done)
            self.assertTrue(pending)

    def test_order_and_bounds(self):
        rows = [('A', str(i), 'u', 'MONTHLY', '200001', '202512') for i in range(400)]
        rows += [('B', 'a', 'u', 'ANNUAL', '2010', '2020'),
                 ('B', 'b', None, 'ANNUAL', None, None)]
        jobs = q.split(rows)
        self.assertEqual(jobs, q.split(reversed(rows)))
        self.assertEqual(sum(j[-1] for j in jobs), len(rows))
        self.assertEqual(list(jobs[-1][2]), ['b'])
        self.assertEqual(jobs[1][1], 'B')
        for freq, agency, codes, size in jobs:
            self.assertLessEqual(size, 250)
            self.assertLessEqual(len(q.pilot.request(agency,codes,250)), q.MAX_URL)
            if freq == 'MONTHLY':
                self.assertLessEqual(size*312, q.MAX_POINTS)
        with self.assertRaises(ValueError):
            q.split(rows + rows)

    def test_intervals_and_address(self):
        rows = [('A', 'c%04d'%i + '@_'*7, 'u', 'ANNUAL', '2010', '2021') for i in range(250)]
        for _, agency, codes, _ in q.split(rows):
            self.assertLessEqual(len(q.pilot.request(agency,codes,250)), q.MAX_URL)
        rows = [('A', 'x', 'u', 'DAILY', '19000101', '19991231'),
                ('A', 'y', 'u', 'DAILY', '20000101', '20200101')]
        self.assertEqual(len(q.split(rows)), 2)

    def test_existing_work(self):
        jobs = [('ANNUAL','X',{str(i):'u'},1) for i in range(3)]
        md5 = 'b'*32
        name = '000001-' + q.signature(jobs[1]) + '-' + md5 + '-' + 'c'*64 + '.zip'
        entry = dict(Name=name, Hashes={'md5':md5})
        self.assertEqual(q.index([entry],jobs), {1:name})
        for invalid in ([entry,entry],[dict(entry,Hashes={'md5':'bad'})]):
            with self.assertRaises(ValueError):
                q.index(invalid,jobs)
        with self.assertRaises(ValueError):
            q.index([entry],[jobs[0]]*3)
