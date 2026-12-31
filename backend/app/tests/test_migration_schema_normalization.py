"""Pure tests for migration verifier schema-dump normalization."""

import pytest

from scripts.verify_migrations import normalize_schema_dump


def test_schema_normalization_ignores_only_column_order() -> None:
    initialized = [
        "CREATE TABLE public.about (",
        "    singleton_key smallint DEFAULT 1 NOT NULL,",
        "    headline character varying(160) NOT NULL,",
        "    CONSTRAINT ck_about_singleton_key_one CHECK (singleton_key = 1),",
        "    CONSTRAINT uq_about_singleton_key UNIQUE (singleton_key)",
        ");",
        "CREATE INDEX ix_about_headline ON public.about USING btree (headline);",
    ]
    migrated = [
        "CREATE TABLE public.about (",
        "    headline character varying(160) NOT NULL,",
        "    singleton_key smallint DEFAULT 1 NOT NULL,",
        "    CONSTRAINT ck_about_singleton_key_one CHECK (singleton_key = 1),",
        "    CONSTRAINT uq_about_singleton_key UNIQUE (singleton_key)",
        ");",
        "CREATE INDEX ix_about_headline ON public.about USING btree (headline);",
    ]

    assert normalize_schema_dump(initialized) == normalize_schema_dump(migrated)


@pytest.mark.parametrize(
    "changed_definition",
    [
        "    headline text NOT NULL,",
        "    headline character varying(160),",
        "    headline character varying(160) DEFAULT 'different' NOT NULL,",
    ],
)
def test_schema_normalization_detects_column_definition_changes(
    changed_definition: str,
) -> None:
    expected = normalize_schema_dump(
        [
            "CREATE TABLE public.about (",
            "    singleton_key smallint DEFAULT 1 NOT NULL,",
            "    headline character varying(160) NOT NULL",
            ");",
        ]
    )
    changed = normalize_schema_dump(
        [
            "CREATE TABLE public.about (",
            changed_definition,
            "    singleton_key smallint DEFAULT 1 NOT NULL",
            ");",
        ]
    )

    assert changed != expected


def test_schema_normalization_detects_constraint_and_index_changes() -> None:
    baseline = normalize_schema_dump(
        [
            "CREATE TABLE public.about (",
            "    id integer NOT NULL,",
            "    headline character varying(160) NOT NULL,",
            "    CONSTRAINT about_pkey PRIMARY KEY (id),",
            "    CONSTRAINT uq_about_headline UNIQUE (headline)",
            ");",
            "ALTER TABLE ONLY public.about ADD CONSTRAINT fk_about_owner FOREIGN KEY (id) REFERENCES public.users(id);",
            "CREATE INDEX ix_about_headline ON public.about USING btree (headline);",
        ]
    )
    changed_constraint = normalize_schema_dump(
        [
            "CREATE TABLE public.about (",
            "    id integer NOT NULL,",
            "    headline character varying(160) NOT NULL,",
            "    CONSTRAINT about_pkey PRIMARY KEY (id),",
            "    CONSTRAINT uq_about_headline UNIQUE (headline, id)",
            ");",
            "ALTER TABLE ONLY public.about ADD CONSTRAINT fk_about_owner FOREIGN KEY (id) REFERENCES public.users(id);",
            "CREATE INDEX ix_about_headline ON public.about USING btree (headline);",
        ]
    )
    changed_primary_key = normalize_schema_dump(
        [
            "CREATE TABLE public.about (",
            "    id integer NOT NULL,",
            "    headline character varying(160) NOT NULL,",
            "    CONSTRAINT about_pkey PRIMARY KEY (headline),",
            "    CONSTRAINT uq_about_headline UNIQUE (headline)",
            ");",
            "ALTER TABLE ONLY public.about ADD CONSTRAINT fk_about_owner FOREIGN KEY (id) REFERENCES public.users(id);",
            "CREATE INDEX ix_about_headline ON public.about USING btree (headline);",
        ]
    )
    changed_foreign_key = normalize_schema_dump(
        [
            "CREATE TABLE public.about (",
            "    id integer NOT NULL,",
            "    headline character varying(160) NOT NULL,",
            "    CONSTRAINT about_pkey PRIMARY KEY (id),",
            "    CONSTRAINT uq_about_headline UNIQUE (headline)",
            ");",
            "ALTER TABLE ONLY public.about ADD CONSTRAINT fk_about_owner FOREIGN KEY (id) REFERENCES public.other_users(id);",
            "CREATE INDEX ix_about_headline ON public.about USING btree (headline);",
        ]
    )
    changed_index = normalize_schema_dump(
        [
            "CREATE TABLE public.about (",
            "    headline character varying(160) NOT NULL,",
            "    CONSTRAINT uq_about_headline UNIQUE (headline)",
            ");",
            "CREATE INDEX ix_about_headline ON public.about USING btree (id);",
        ]
    )

    assert changed_constraint != baseline
    assert changed_primary_key != baseline
    assert changed_foreign_key != baseline
    assert changed_index != baseline


def test_table_definitions_with_nested_commas_are_parsed_without_splitting_columns() -> None:
    first = normalize_schema_dump(
        [
            "CREATE TABLE public.numeric_values (",
            "    amount numeric(10, 2) DEFAULT 1.25 NOT NULL,",
            "    label text DEFAULT 'left,right' NOT NULL",
            ");",
        ]
    )
    reordered = normalize_schema_dump(
        [
            "CREATE TABLE public.numeric_values (",
            "    label text DEFAULT 'left,right' NOT NULL,",
            "    amount numeric(10, 2) DEFAULT 1.25 NOT NULL",
            ");",
        ]
    )

    assert first == reordered
