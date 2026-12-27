"""Partes puras do agente. O caminho inteiro, com Docker de verdade: scripts/check-local-agent.sh.

    docker run --rm hub-agente:latest python3 -m unittest discover -s /agent
"""
import unittest

import agent

JOB = {"id": 1, "kind": "create", "uid": "0" * 8 + "-0000-4000-8000-" + "0" * 12, "name": "flamengo-local", "port": None}


class FakeHub:
    def __init__(self, canceled=False):
        self.sent, self.canceled = [], canceled

    def insist(self, method, path, body=None, timeout=30):
        self.sent.append(body)
        return {"canceled": self.canceled}


class AgentTest(unittest.TestCase):
    def job(self, **over):
        return agent.Job(FakeHub(over.pop("canceled", False)), None, {**JOB, **over}, False)

    def test_so_aceita_as_acoes_da_lista(self):
        for kind in ("run", "", "fail_step", "exec"):
            with self.assertRaises(agent.Failure):
                self.job(kind=kind)

    def test_recusa_nome_e_uid_estranhos(self):
        for over in ({"name": 'x"; DROP'}, {"name": "../x"}, {"uid": "x"}):
            with self.assertRaises(agent.Failure):
                self.job(**over)

    def test_so_a_imagem_oficial_do_postgres(self):
        self.assertTrue(agent.IMAGE.match("postgres:16-bookworm"))
        for image in ("evil/postgres:16", "postgres", "postgres:16@sha256:x", "reg.io/postgres:16"):
            self.assertFalse(agent.IMAGE.match(image))

    def test_postgres_so_em_127_0_0_1(self):
        binding = self.job().container_config("postgres:16", 15200)["HostConfig"]["PortBindings"]["5432/tcp"]
        self.assertEqual(binding, [{"HostIp": "127.0.0.1", "HostPort": "15200"}])

    def test_passos_e_cancelamento(self):
        job = self.job()
        job.step("postgres")
        job.step("v0")
        self.assertEqual([s["status"] for s in job.steps], ["passed", "running", "pending", "pending"])
        job.fail_step()
        self.assertEqual(job.steps[1]["status"], "failed")
        with self.assertRaises(agent.Canceled):
            self.job(canceled=True).step("postgres")

    def test_last_error_prefere_o_erro_do_postgres(self):
        out = "Running Changeset\nReason: liquibase.exception.DatabaseException: ERROR: relation \"x\" already exists\nUnexpected error running Liquibase"
        self.assertEqual(agent.last_error(out), 'ERROR: relation "x" already exists')


if __name__ == "__main__":
    unittest.main()
