"""Changes to portable action rights are reviewable. Demo records are never instructions."""
import pytest
from services import zhixing_sync as s

def sample():
    catalog={"version":"3.1.0","sha256":"a"*64,"governance":["审批与执行分离"],
             "families":[{"id":"project","title":"项目","question":"交付什么","focus":"验收",
                          "boundary":"本人核对","objects":[]}]}
    diagrams={"project":{"nodes":[["x","成果",0,0,0,"semantic"],["go","交付",0,0,0,"execution"]]}}
    action={k:"普通字段" for k in ("actor","trigger","pre","permission","input","output","before","after","evidence","exception")}
    action.update(rules=["project.check"],target="project.x")
    tables={"contracts":{"project.go":action},
            "contract-rules":{"project.check":dict(name="复核",attributes=["依据"],definition="独立复核",
                    group="governance",concept="Rule",supplemental=True)},
            "case-data":dict(id="example",title="隔离示例",objects=["不得变为规则"],edges=[],scenarios=[],schemaVersion="3.0.0")}
    return catalog,diagrams,tables


def guards(data):
    result={}
    s._contracts(*data,result.__setitem__)
    return result

@pytest.mark.parametrize("field,category",[("actor","permission"),("permission","permission"),("trigger","rule"),
                                           ("exception","rule"),("evidence","rule")])
def test_distinguish_action_and_permission(field,category):
    data=sample()
    first=guards(data)
    data[2]["contracts"]["project.go"][field]="新条件"
    changes=s.compare(data[0],data[0],first,guards(data))
    assert len(changes)==1 and changes[0]["category"]==category
    assert "新条件" in changes[0]["after"] and "普通字段" in changes[0]["before"]

def test_contract_rule_changes_do_not_include_example():
    data=sample()
    first=guards(data)
    data[2]["case-data"]["objects"]=["另一个示例"]
    assert first==guards(data) and "不得变为规则" not in str(first)
    data[2]["contract-rules"]["project.check"]["definition"]="修订复核方式"
    change,=s.compare(data[0],data[0],first,guards(data))
    assert change["category"]=="rule" and "修订复核方式" in change["after"]

@pytest.mark.parametrize("edit",[lambda d:d["contracts"].clear(),
                                lambda d:d["contract-rules"].clear(),
                                lambda d:d["contracts"]["project.go"].update(target="project.go"),
                                lambda d:d["contracts"]["project.go"].update(actor=""),
                                lambda d:d["contracts"]["project.go"].update(unparsed="新权限"),
                                lambda d:d["contract-rules"]["project.check"].update(supplemental=False)])
def test_incomplete_contracts_block_projection(edit):
    data=sample()
    edit(data[2])
    with pytest.raises(ValueError):
        guards(data)
