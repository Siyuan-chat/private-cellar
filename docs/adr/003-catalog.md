# Schema v2 与本地收藏域

保留 001.sql 和全部库存契约。新库事务内依次执行 001 和 002。旧库不隐式升级。停服后 cellar-schema upgrade 在写锁下核验结构、外键、完整性和重放，通过独立只读连接做 SQLite 一致副本，校验副本，再逐句执行 002 并复核后提交。重复运行只核验。失败回滚，保留已完成备份。未知版本拒绝。restore 只恢复到不存在的文件。切换前保留当前库和登记目录，升级后新增的命令、资料和媒体不会出现在旧备份。

release_metadata 只扩展原 release，允许未知。external_location 与 bottle_location_detail 只细分在外持有瓶，缺行即未细分。位置入柜或终结在同事务解关联。tag、bottle_tag、collection、collection_item 独立于计数，智能规则采用有限字段合取。domain_revision 全局串行校验与库存快照共同冻结对象和规则。operation_record 保存最小收据，不存正文。媒体存 media_asset BLOB 和 media_link，按内容共享。内存暂存，解码校验后原图与缩略图同事务落库，最后引用消失即删除，回滚不留悬挂文件。代价是备份包含图片。无安全擦除承诺。收藏接口限本机 Owner，受限客户端不扩权。
