-- 仅用于已发布的旧库。首次安装执行同目录的完整基线。先备份，停写后由迁移账号执行一次。
-- 回退应用时保留新增对象，旧应用不依赖新增表，新增视频定位列可空。需物理回退时先归档新增两表和视频定位，
-- 核对备份可读后按总纲版本表、总纲表、商品示范索引、视频定位列的顺序移除。本脚本不执行任何数据删除。
BEGIN;

ALTER TABLE harness_references ADD COLUMN start_seconds INTEGER;
-- 历史无定位信息的素材保持空值，由资料管理员复核，不能给所有视频套用演示时间。
CREATE INDEX ix_harness_demo_product ON harness_demonstrations (shop_id, product_id, created_at, id);

CREATE TABLE harness_playbooks (
    shop_id VARCHAR(100) NOT NULL,
    product_id VARCHAR(64) NOT NULL,
    revision INTEGER NOT NULL,
    active_version INTEGER,
    PRIMARY KEY (shop_id, product_id)
);

CREATE TABLE harness_playbook_versions (
    shop_id VARCHAR(100) NOT NULL,
    product_id VARCHAR(64) NOT NULL,
    version INTEGER NOT NULL,
    summary VARCHAR NOT NULL,
    examples JSON NOT NULL,
    manual BOOLEAN NOT NULL,
    based_on INTEGER,
    provider VARCHAR(32) NOT NULL,
    model VARCHAR(128) NOT NULL,
    author VARCHAR(128) NOT NULL,
    created_at BIGINT NOT NULL,
    status VARCHAR(16) NOT NULL,
    reviewer VARCHAR(128),
    reviewed_at BIGINT,
    PRIMARY KEY (shop_id, product_id, version),
    FOREIGN KEY (shop_id, product_id) REFERENCES harness_playbooks (shop_id, product_id)
);

COMMIT;
