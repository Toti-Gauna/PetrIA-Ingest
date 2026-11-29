"""Production, first production, fracturing, and the quarantine table.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-29
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

# Plain fixed SQL on purpose: no string templates.


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE geo.production_monthly (
          idpozo     bigint   NOT NULL REFERENCES geo.well_records (idpozo),
          anio       smallint NOT NULL CHECK (anio BETWEEN 1900 AND 2100),
          mes        smallint NOT NULL CHECK (mes BETWEEN 1 AND 12),
          prod_pet   numeric,          -- oil, as published (unit NOT verified)
          prod_gas   numeric,          -- gas, as published (unit NOT verified)
          prod_agua  numeric,          -- water, as published (unit NOT verified)
          load_id    bigint NOT NULL REFERENCES geo.load_runs (id),
          PRIMARY KEY (idpozo, anio, mes)
        );
        COMMENT ON TABLE geo.production_monthly IS
          'One row per idpozo and month. Units as published, not verified. '
          'Source: Secretaria de Energia, Capitulo IV unconventional production.';
        """
    )
    op.execute(
        """
        CREATE TABLE geo.first_production (
          idpozo            bigint PRIMARY KEY REFERENCES geo.well_records (idpozo),
          anio              smallint NOT NULL CHECK (anio BETWEEN 1900 AND 2100),
          mes               smallint NOT NULL CHECK (mes BETWEEN 1 AND 12),
          may_be_truncated  boolean  NOT NULL,   -- 2006-01 is the start of the dataset
          load_id           bigint NOT NULL REFERENCES geo.load_runs (id)
        );
        COMMENT ON TABLE geo.first_production IS
          'First production month per idpozo, as published. 2006-01 may be the start '
          'of the dataset, not the real first month (flagged, never corrected).';
        """
    )
    op.execute(
        """
        CREATE TABLE geo.fracturing (
          op_id                          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          idpozo                         bigint NOT NULL REFERENCES geo.well_records (idpozo),
          anio                           smallint,
          mes                            smallint,
          tipo_terminacion               text,
          longitud_rama_horizontal_m     numeric,
          cantidad_fracturas             numeric,
          arena_bombeada_nacional_tn     numeric,
          arena_bombeada_importada_tn    numeric,
          agua_inyectada_m3              numeric,
          co2_inyectado_m3               numeric,
          presion_maxima_psi             numeric,
          potencia_equipos_fractura_hp   numeric,
          raw                            jsonb NOT NULL,   -- the whole row as published
          load_id                        bigint NOT NULL REFERENCES geo.load_runs (id)
        );
        CREATE INDEX fracturing_idpozo_idx ON geo.fracturing (idpozo);
        COMMENT ON TABLE geo.fracturing IS
          'One row per fracturing operation (op_id); idpozo links it to its well. '
          'Zeros kept as published. Source: Secretaria de Energia, Adjunto IV.';
        """
    )
    op.execute(
        """
        CREATE TABLE geo.orphan_rows (
          id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          source   text NOT NULL CHECK (source IN ('production', 'fracturing',
                                                   'first_production')),
          reason   text NOT NULL CHECK (reason IN ('unknown_idpozo',
                                                   'conflicting_duplicate')),
          idpozo   bigint,
          line     integer NOT NULL,             -- line number in the file
          raw      jsonb NOT NULL,               -- the row exactly as published
          load_id  bigint NOT NULL REFERENCES geo.load_runs (id)
        );
        CREATE INDEX orphan_rows_source_idx ON geo.orphan_rows (source);
        COMMENT ON TABLE geo.orphan_rows IS
          'Quarantine: rows we cannot link to a well, kept raw. Never dropped, never '
          'invented.';
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE geo.orphan_rows")
    op.execute("DROP TABLE geo.fracturing")
    op.execute("DROP TABLE geo.first_production")
    op.execute("DROP TABLE geo.production_monthly")
