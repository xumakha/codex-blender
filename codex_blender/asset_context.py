"""Deterministic library retrieval; the complete inventory remains authoritative."""
import re
import unicodedata


def words(text):
    text=unicodedata.normalize('NFKD',text.casefold().replace('đ','d'))
    return set(re.findall(r'[a-z0-9]+',''.join(c for c in text if not unicodedata.combining(c)))) - {
        'the','and','with','from','cho','cua','cac','nhung','mot','va','co','can','tao','bo','model','asset'}


def compact_model(model):
    keys=('path','name','dimensions','category','rigged','movable_parts','animation_support',
          'attachment_points','pivot','component_assets','assembly_recipe','prepared_assembly')
    item={k:model[k] for k in keys if k in model}
    if model.get('description'):item['description']=model['description'][:200]
    if model.get('tags'):item['tags']=model['tags'][:10]
    return item


def select_models(models,query,limit=64):
    """Rank the entire registry, retain basic parts and all recipe dependencies."""
    tokens=words(query)
    def score(model):
        return (4*len(tokens & words(model.get('name','')+' '+model['path']))
                +len(tokens & words(str(model.get('tags',[]))+' '+model.get('description',''))))
    # Ties between a complete asset and its similarly named parts go to the
    # finished asset. Keep relevance first so unrelated assemblies cannot win.
    ranked=sorted(models,key=lambda m:(-score(m),not bool(m.get('prepared_assembly')),
                                      bool(m.get('internal')),m['path']))
    selected={m['path']:m for m in ranked[:limit]}
    for model in models:
        path=model['path'].casefold()
        if ('core-' in path or '/primitives-' in path or path.startswith('primitives-')):
            selected[model['path']]=model
    by_path={m['path']:m for m in models}
    pending=list(selected.values())
    while pending:
        model=pending.pop()
        recipe=model.get('prepared_assembly',{})
        for obj in recipe.get('objects',[]):
            if not isinstance(obj,dict):continue
            path=obj.get('asset')
            if path in by_path and path not in selected:
                selected[path]=by_path[path];pending.append(by_path[path])
    return [compact_model(m) for m in selected.values()]
