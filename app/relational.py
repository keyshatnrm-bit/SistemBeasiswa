"""Penyimpanan relasional v2. Tidak pernah mengubah struktur v1 di tempat."""
import json
import math
from functools import cached_property

from sqlalchemy import MetaData, inspect
from sqlalchemy.orm import declarative_base, relationship
from sqlalchemy.dialects.mysql import DOUBLE
from .store import (db, Criterion, Assessment, Student, Prediction, User, _Seed,
                    seed_parameters, signature as config_signature, _now)

Base = declarative_base(metadata=MetaData())
Base.query = db.session.query_property()
SHARED = [x.__table__ for x in (User, Student, Criterion, Assessment, Prediction, _Seed)]
# Preserve binary64 on MySQL as well as SQLite; SQLAlchemy MySQL DOUBLE
# returns Decimal (rounded) unless asdecimal=False is explicit.
Real = db.Double(asdecimal=False).with_variant(DOUBLE(asdecimal=False), 'mysql')


class Predicate:
    """Batas adalah satu literal numerik. Pertahankan tipe/leksikal untuk sidik model lama."""
    category = db.Column(db.String(160))
    lower_token = db.Column(db.String(164))
    upper_token = db.Column(db.String(164))
    closed_left = db.Column(db.Boolean)
    closed_right = db.Column(db.Boolean)
    integers = db.Column(db.Boolean)
    score = db.Column(db.Integer, nullable=False)

    @property
    def rule(self):
        if self.category is not None:
            return {'type': 'category', 'value': self.category}
        return dict(type='range', min=json.loads(self.lower_token) if self.lower_token is not None else None,
                    max=json.loads(self.upper_token) if self.upper_token is not None else None,
                    min_inclusive=self.closed_left, max_inclusive=self.closed_right, integer=self.integers)

    @rule.setter
    def rule(self, r):
        from .store import number
        if r.get('type') == 'category' and set(r) == {'type','value'} and isinstance(r['value'],str) and 0 < len(r['value']) <= 160:
            self.category = r['value']; self.lower_token = self.upper_token = None
            self.closed_left = self.closed_right = self.integers = None
        elif r.get('type') == 'range' and set(r) == {'type','min','max','min_inclusive','max_inclusive','integer'}:
            if any(type(r[k]) is not bool for k in ('min_inclusive','max_inclusive','integer')):
                raise ValueError('Bendera rentang tidak sah.')
            def token(value):
                if value is None: return None
                number(value)
                return json.dumps(value,allow_nan=False)
            self.category=None; self.lower_token=token(r['min']); self.upper_token=token(r['max'])
            self.closed_left=r['min_inclusive']; self.closed_right=r['max_inclusive']; self.integers=r['integer']
        else:
            raise ValueError('Bentuk aturan tidak dikenal. Sumber tetap utuh.')


def rule_checks():
    return (db.CheckConstraint('score BETWEEN 1 AND 5'), db.CheckConstraint(
        '(category IS NOT NULL AND lower_token IS NULL AND upper_token IS NULL AND closed_left IS NULL AND closed_right IS NULL AND integers IS NULL) OR '
        '(category IS NULL AND (lower_token IS NOT NULL OR upper_token IS NOT NULL) AND closed_left IS NOT NULL AND closed_right IS NOT NULL AND integers IS NOT NULL)'))


class ScaleRule(Predicate, Base):
    __tablename__='skala_penilaian'
    id=db.Column(db.Integer,primary_key=True)
    criterion_id=db.Column(db.ForeignKey(Criterion.id,ondelete='CASCADE'),nullable=False,index=True)
    criterion=relationship(Criterion,back_populates='rules_v2')
    __table_args__=rule_checks()


Criterion.rules_v2=relationship(ScaleRule,back_populates='criterion',cascade='all, delete-orphan',passive_deletes=True)


class Version(Base):
    __tablename__='konfigurasi_wp'
    signature=db.Column(db.String(64),primary_key=True)
    items=relationship('Item',order_by='Item.pos',cascade='all, delete-orphan',lazy='selectin')

    def specs(self):
        return [dict(code=i.code,name=i.name,kind=i.kind,weight=i.weight,
                     scales=[dict(r.rule,score=r.score) for r in i.rules]) for i in self.items]


class Item(Base):
    __tablename__='detail_bobot'
    signature=db.Column(db.ForeignKey(Version.signature),primary_key=True)
    pos=db.Column(db.Integer,primary_key=True,autoincrement=False)
    code=db.Column(db.String(64),nullable=False); name=db.Column(db.String(120),nullable=False)
    weight=db.Column(Real,nullable=False); kind=db.Column(db.String(8),nullable=False)
    rules=relationship('FrozenRule',order_by='FrozenRule.seq',cascade='all, delete-orphan',lazy='selectin')
    __table_args__=(db.UniqueConstraint('signature','code'),db.CheckConstraint('weight>0'),
                    db.CheckConstraint("kind IN ('benefit','cost')"))


class FrozenRule(Predicate, Base):
    __tablename__='aturan_versi'
    signature=db.Column(db.String(64),primary_key=True)
    pos=db.Column(db.Integer,primary_key=True,autoincrement=False)
    seq=db.Column(db.Integer,primary_key=True,autoincrement=False)
    __table_args__=(db.ForeignKeyConstraint(['signature','pos'],[Item.signature,Item.pos]),*rule_checks())


class Run(Base):
    __tablename__='perhitungan_wp'
    id=db.Column(db.Integer,primary_key=True)
    created_at=db.Column(db.DateTime(timezone=True),nullable=False,default=_now)
    signature=db.Column(db.ForeignKey(Version.signature),nullable=False,index=True)
    version=relationship(Version)
    basis=db.Column(db.String(48)); threshold=db.Column(Real); model_run=db.Column(db.String(32))
    has_matrix=db.Column(db.Boolean,nullable=False)
    results=relationship('Result',order_by='Result.pos',cascade='all, delete-orphan')

    @property
    def has_results(self): return True

    @cached_property
    def payload(self):
        # Relasi berisi S historis. Penyebut, seri dan kelas dihasilkan dalam satu lingkup run.
        scores=[r.s for r in self.results]; largest=max(scores,default=1)
        total=math.fsum(s/largest for s in scores); rows=[]; matrix={}; last=None; place=0
        for i,r in enumerate(self.results,1):
            if r.s!=last: place=i; last=r.s
            rows.append(dict(code=r.code,s=r.s,v=(r.s/largest)/total,rank=place,
                             label=None if self.threshold is None else int(r.s>=self.threshold)))
            if self.has_matrix: matrix[r.code]=[c.score for c in r.cells]
        out=dict(specs=self.version.specs(),rows=rows,threshold=self.threshold,model_run=self.model_run)
        if self.basis is not None: out['basis']=self.basis
        if self.has_matrix: out['matrix']=matrix
        return out

    @classmethod
    def freeze(cls, sig, p):
        if not isinstance(p,dict) or not {'specs','rows','threshold','model_run'}<=p.keys() or p.keys()-{'specs','rows','threshold','model_run','basis','matrix'}:
            raise ValueError('Arsip nonstandar: jangan migrasikan tanpa keputusan pemilik.')
        specs=p['specs']; rows=p['rows']; matrix=p.get('matrix'); t=p['threshold']
        if config_signature(specs)!=sig or not specs or not isinstance(rows,list): raise ValueError('Konfigurasi atau hasil tidak cocok.')
        if t is not None and (not math.isfinite(t) or t<=0): raise ValueError('Ambang tidak sah.')
        if matrix is not None and (not isinstance(matrix,dict) or set(matrix)!={r['code'] for r in rows}):
            raise ValueError('Matriks arsip tidak cocok dengan hasil.')
        version=db.session.get(Version,sig)
        if version is None:
            version=Version(signature=sig)
            for pos,s in enumerate(specs):
                item=Item(pos=pos,code=s['code'],name=s['name'],weight=s['weight'],kind=s['kind'])
                for seq,scale in enumerate(s['scales']):
                    rule=FrozenRule(seq=seq,score=scale['score']); rule.rule={k:v for k,v in scale.items() if k!='score'}; item.rules.append(rule)
                version.items.append(item)
        obj=cls(signature=sig,version=version,basis=p.get('basis'),threshold=t,model_run=p['model_run'],has_matrix=matrix is not None)
        for pos,r in enumerate(rows):
            if not math.isfinite(r['s']) or r['s']<=0 or (pos and rows[pos-1]['s']<r['s']): raise ValueError('Urutan atau S arsip tidak sah.')
            result=Result(pos=pos,code=r['code'],s=r['s'])
            if matrix is not None:
                x=matrix[r['code']]
                if len(x)!=len(specs) or any(type(v) is not int or not 1<=v<=5 for v in x): raise ValueError('Sel skor tidak cocok.')
                result.cells=[Cell(col=j,score=v) for j,v in enumerate(x)]
            obj.results.append(result)
        if obj.payload != p: raise ValueError('Arsip tidak dapat direkonstruksi persis; sumber tidak diubah.')
        del obj.payload
        return obj


class Result(Base):
    __tablename__='hasil_wp'
    run_id=db.Column(db.ForeignKey(Run.id),primary_key=True); code=db.Column(db.String(64),primary_key=True)
    pos=db.Column(db.Integer,nullable=False); s=db.Column(Real,nullable=False)
    cells=relationship('Cell',order_by='Cell.col',cascade='all, delete-orphan',lazy='selectin')
    __table_args__=(db.UniqueConstraint('run_id','pos'),db.CheckConstraint('s>0'))


class Cell(Base):
    __tablename__='detail_perhitungan_wp'
    run_id=db.Column(db.Integer,primary_key=True,autoincrement=False); code=db.Column(db.String(64),primary_key=True)
    col=db.Column(db.Integer,primary_key=True,autoincrement=False); score=db.Column(db.Integer,nullable=False)
    __table_args__=(db.ForeignKeyConstraint(['run_id','code'],[Result.run_id,Result.code]),db.CheckConstraint('score BETWEEN 1 AND 5'))


def initialize(seed=True, *, uas=False, option_b=False):
    eng=db.engine; tables=set(inspect(eng).get_table_names()); expected={t.name for t in SHARED}|set(Base.metadata.tables)
    from .security import applicant_review_enabled
    if applicant_review_enabled():
        from .intake import REVIEW
        tables.discard(REVIEW.name)
    if tables and tables!=expected: raise ValueError('Target bukan basis v2 lengkap/kosong. Gunakan database baru, bukan init pada v1.')
    db.metadata.create_all(eng,tables=SHARED); Base.metadata.create_all(eng)
    if seed: seed_parameters(uas=uas, option_b=option_b); db.session.commit()
