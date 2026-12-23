"""Reproduz gravação seguida do sincronizador, sem rede ou segredos."""
import base64
import importlib.util
import os
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parent))
import comum as C
import sincronizar as S

class MemoriaPersistente(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.cwd=os.getcwd();os.chdir(self.tmp.name)
        self.path='MEMORIA/memoria-longa.md';Path('MEMORIA').mkdir()
        self.antigo='# Fatos\n\n- fato anterior\n';Path(self.path).write_text(self.antigo)
        self.remoto=self.antigo;self.remote_sha=1;self.publicacoes=0
    def tearDown(self):
        os.chdir(self.cwd);self.tmp.cleanup()
    def api(self,metodo,caminho,corpo=None):
        if metodo=='PUT':
            if self.remoto is None:
                if corpo.get('sha') is not None:raise RuntimeError('GitHub API PUT → HTTP 409')
            elif corpo.get('sha')!=str(self.remote_sha):
                raise RuntimeError('GitHub API PUT → HTTP 409')
            self.remoto=base64.b64decode(corpo['content']).decode();self.remote_sha+=1;self.publicacoes+=1;return {}
        if metodo=='GET':
            if self.remoto is None:raise RuntimeError('GitHub API GET → HTTP 404')
            return {'sha':str(self.remote_sha),'content':base64.b64encode(self.remoto.encode()).decode()}
        raise AssertionError(metodo)
    def sincronizar(self):
        # Usa subir() real e hashes reais dos bytes; a escrita direta já foi persistida.
        antes = self.publicacoes
        S._salvar_base({self.path:S._sha(self.antigo.encode())})
        with patch.object(S,'listar_remoto',side_effect=lambda:{self.path:S._sha(self.remoto.encode())}),patch.object(S,'_http',side_effect=self.api):
            self.assertEqual(S.subir(),0)
        self.assertEqual(self.publicacoes,antes, "não reenvia escrita já confirmada pela API")
    def test_escrita_nao_e_desfeita(self):
        with patch.object(C,'gh',side_effect=self.api):
            self.assertTrue(C.acrescentar_memoria(self.path,'- CODIGO-PERSISTENTE'))
        self.assertIn('CODIGO-PERSISTENTE',self.remoto)
        self.sincronizar()
        self.assertIn('CODIGO-PERSISTENTE',self.remoto)
        self.assertIn('fato anterior',self.remoto)
        self.assertEqual(Path(self.path).read_text(),self.remoto)
    def test_duas_escritas_preservadas(self):
        with patch.object(C,'gh',side_effect=self.api):
            C.acrescentar_memoria(self.path,'- PRIMEIRO')
            C.acrescentar_memoria(self.path,'- SEGUNDO')
        self.sincronizar()
        self.assertIn('PRIMEIRO',self.remoto);self.assertIn('SEGUNDO',self.remoto)
    def test_api_falhou_nao_confirma(self):
        with patch.object(C,'gh',side_effect=RuntimeError('indisponivel')):
            with self.assertRaises(RuntimeError):C.acrescentar_memoria(self.path,'- NAO-GRAVADO')
        self.assertEqual(Path(self.path).read_text(),self.antigo)
    def test_espelho_falhou_nao_confirma(self):
        with patch.object(C,'gh',side_effect=self.api),patch.object(C,'_gravar_local_memoria',side_effect=OSError('disco')):
            with self.assertRaises(OSError):C.acrescentar_memoria(self.path,'- DADO')
    def test_cria_pasta_primeira_gravacao(self):
        Path(self.path).unlink();Path('MEMORIA').rmdir();self.remoto=None;self.remote_sha=0
        with patch.object(C,'gh',side_effect=self.api):
            C.acrescentar_memoria(self.path,'- PRIMEIRO',titulo='# Fatos')
        self.assertIn('PRIMEIRO',Path(self.path).read_text())
    def test_stale_local_copy_cannot_overwrite_remote_memory(self):
        self.remoto=self.antigo.rstrip()+'\\n\\n- alteração remota concorrente\\n'
        with patch.object(C,'gh',side_effect=self.api):
            self.assertTrue(C.acrescentar_memoria(self.path,'- NOVA LINHA'))
        self.assertIn('alteração remota concorrente',self.remoto)
        self.assertIn('NOVA LINHA',self.remoto)
    def test_put_accepted_response_lost_is_verified_not_reported_failed(self):
        calls={'put':0}
        def api_incerta(metodo,caminho,corpo=None):
            if metodo=='GET':
                return {'sha':'sha-teste','content':base64.b64encode(self.remoto.encode()).decode()}
            if metodo=='PUT':
                self.remoto=base64.b64decode(corpo['content']).decode();calls['put']+=1
                raise RuntimeError('GitHub API PUT: transporte indisponível')
            raise AssertionError(metodo)
        with patch.object(C,'gh',side_effect=api_incerta):
            self.assertTrue(C.acrescentar_memoria(self.path,'- INCERTO-CONFIRMADO'))
        self.assertEqual(calls['put'],1, 'não repete uma gravação de resultado incerto')
        self.assertEqual(self.remoto.count('INCERTO-CONFIRMADO'),1)
        self.assertEqual(Path(self.path).read_text().strip(),self.remoto.strip())

if __name__=='__main__':unittest.main()
